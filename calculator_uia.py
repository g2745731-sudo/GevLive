"""Calculator-only bounded arithmetic. No global input, clipboard, shell commands or eval."""
from __future__ import annotations
from decimal import Decimal,localcontext,InvalidOperation
import base64,json,os,queue,re,subprocess,threading,time
from pathlib import Path
from calculator_contract import normalize_expression, normalize_result
import window_scope

BUTTONS={str(i):f'num{i}Button' for i in range(10)}
BUTTONS.update({'+':'plusButton','-':'minusButton','*':'multiplyButton','/':'divideButton','=':'equalButton'})
PS=r"""
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
function reply($data) { [Console]::WriteLine((ConvertTo-Json -Compress -Depth 4 $data));[Console]::Out.Flush() }
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $req=ConvertFrom-Json -InputObject ([Console]::In.ReadLine())
    $A=[System.Windows.Automation.AutomationElement];$P=[System.Windows.Automation.PropertyCondition]
    $scope=[System.Windows.Automation.TreeScope]::Descendants
    $known=@('clearButton','num0Button','num1Button','num2Button','num3Button','num4Button','num5Button','num6Button','num7Button','num8Button','num9Button','plusButton','minusButton','multiplyButton','divideButton','equalButton')
    function CurrentRoot {
        $r=$A::FromHandle([IntPtr]([Int64]$req.hwnd))
        if($null -eq $r -or ($r.Current.ProcessId -ne [int]$req.rootPid -and $r.Current.ProcessId -ne [int]$req.calcPid)){throw 'window'}
        return $r
    }
    function GetUnique($root,$id,$button) {
        $conditions=@($P::new($A::AutomationIdProperty,[string]$id),
            $P::new($A::ProcessIdProperty,[int]$req.calcPid),
            $P::new($A::IsOffscreenProperty,[bool]$false),
            $P::new($A::IsPasswordProperty,[bool]$false))
        if($button){$conditions+=@($P::new($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button),
                                    $P::new($A::IsEnabledProperty,[bool]$true))}
        $filter=[System.Windows.Automation.AndCondition]::new([System.Windows.Automation.Condition[]]$conditions)
        $matches=$root.FindAll($scope,$filter)
        if($matches.Count -ne 1){throw 'unique'}
        return $matches[0]
    }
    function CheckMode($root) {
        # Known header and known display only; fail closed outside Standard / Russian ordinary mode.
        $h=GetUnique $root 'Header' $false
        $name=$h.Current.Name
        if($name -notmatch '^(Standard(?: Calculator(?: mode)?)?|Обычный(?: режим(?: калькулятора)?)?|Стандартный(?: режим(?: калькулятора)?)?)$'){throw 'mode'}
        $display=GetUnique $root 'CalculatorResults' $false
        return $display
    }
    $r=CurrentRoot
    $null=CheckMode $r
    reply @{ok=$true}
    while($null -ne ($line=[Console]::In.ReadLine())){
        try {
            $cmd=ConvertFrom-Json -InputObject $line
            $r=CurrentRoot
            $display=CheckMode $r
            if($cmd.display -eq $true){
                $fmt=[System.Globalization.CultureInfo]::CurrentCulture.NumberFormat
                reply @{ok=$true;display=[string]$display.Current.Name;decimal=$fmt.NumberDecimalSeparator;group=$fmt.NumberGroupSeparator}
            } elseif($known -ccontains [string]$cmd.button){
                $item=GetUnique $r $cmd.button $true
                $pattern=$null
                if(-not $item.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$pattern)){throw 'invoke'}
                ([System.Windows.Automation.InvokePattern]$pattern).Invoke()
                Start-Sleep -Milliseconds 25
                reply @{ok=$true}
            } else {throw 'command'}
        } catch {reply @{ok=$false;error='calculator_control_unavailable'};exit}
    }
} catch {reply @{ok=$false;error='standard_calculator_unavailable'}}
"""
ENC=base64.b64encode(PS.encode('utf-16le')).decode('ascii')

def expected_result(expression):
    expr=normalize_expression(expression)
    nums=re.split(r'([+\-*/])',expr[:-1])
    with localcontext() as ctx:
        ctx.prec=45
        value=Decimal(nums[0])
        for op,digits in zip(nums[1::2],nums[2::2]):
            n=Decimal(digits)
            if op=='+':value+=n
            elif op=='-':value-=n
            elif op=='*':value*=n
            elif op=='/':
                if not n:raise ValueError('Деление на ноль запрещено.')
                value/=n
            if not value.is_finite() or abs(value)>Decimal('1e20'):raise ValueError('Число выходит за пределы безопасного вычисления.')
        return expr,value

def display_number(reply,expected):
    """Read exactly the calculator display and return only a verified numeric value."""
    text=reply.get('display')
    if not isinstance(text,str) or len(text)>160:raise ValueError('Не удалось прочитать число с дисплея.')
    text=text.replace('\u2212','-')
    for c in '\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069':text=text.replace(c,'')
    matches=re.findall(r'[-+]?[0-9][0-9., \u00a0\u202f]*(?:[eE][+-]?[0-9]+)?',text)
    if len(matches)!=1:raise ValueError('Дисплей не содержит одного числа.')
    item=matches[0].strip().replace(' ','').replace('\u00a0','').replace('\u202f','')
    decimal=reply.get('decimal');group=reply.get('group')
    candidates=[]
    if isinstance(decimal,str) and decimal in ('.',','):
        z=item
        if isinstance(group,str) and group in ('.',',') and group!=decimal:z=z.replace(group,'')
        z=z.replace(decimal,'.');candidates.append(z)
    # Known Windows regional formats; accept ambiguity ONLY if independently verified.
    candidates.extend((item.replace(',',''),item.replace('.','').replace(',','.'),item.replace(',','.')))
    for raw in candidates:
        if not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?',raw):continue
        try:
            value=Decimal(raw)
            if expected==expected.to_integral_value():ok=value==expected
            else:ok=abs(value-expected)<=max(Decimal('1e-25'),abs(expected)*Decimal('1e-14'))
            if ok:return normalize_result(format(value.normalize(),'f'))
        except (InvalidOperation,ValueError):continue
    raise ValueError('Число на дисплее не совпало с ожидаемым результатом.')

class _Pipe:
    def __init__(self,scope,authorized,cancel,deadline):
        self.scope=scope;self.authorized=authorized;self.cancel=cancel;self.deadline=deadline
        self.q=queue.Queue(maxsize=4);self.proc=None
    def check(self):
        if self.cancel.is_set() or time.monotonic()>=self.deadline or not self.authorized() or not window_scope.calculator_valid(self.scope):
            raise ValueError('Разрешение отозвано или окно изменилось.')
    def _reader(self):
        try:
            for line in iter(self.proc.stdout.readline,b''):
                if len(line)>4096:break
                try:self.q.put_nowait(json.loads(line.decode('utf-8-sig')))
                except (queue.Full,ValueError):break
        finally:
            try:self.q.put_nowait({'ok':False})
            except queue.Full:pass
    def open(self):
        self.check()
        exe=Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        self.proc=subprocess.Popen([str(exe),'-NoProfile','-NoLogo','-NonInteractive','-EncodedCommand',ENC],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            shell=False,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        threading.Thread(target=self._reader,daemon=True).start()
        return self.send({'hwnd':self.scope.target.hwnd,'rootPid':self.scope.root.pid,'calcPid':self.scope.calculator.pid})
    def send(self,data):
        self.check()
        self.proc.stdin.write((json.dumps(data,ensure_ascii=True)+'\n').encode('ascii'));self.proc.stdin.flush()
        while time.monotonic()<self.deadline:
            self.check()
            try:v=self.q.get(timeout=.05)
            except queue.Empty:continue
            if not isinstance(v,dict) or v.get('ok') is not True:raise ValueError('Нет доступной команды обычного Калькулятора.')
            return v
        raise TimeoutError('Калькулятор не ответил.')
    def close(self):
        if self.proc:
            try:self.proc.stdin.close()
            except OSError:pass
            try:
                self.proc.wait(timeout=.15)
            except subprocess.TimeoutExpired:
                self.proc.kill();self.proc.wait(timeout=1)
            if self.proc.stdout:self.proc.stdout.close()

def calculate(scope,expression,authorized,cancel,timeout=10.5):
    expr,expected=expected_result(expression)
    start_stamp=window_scope.input_stamp()
    # Don't fight a user's physical input if the selected calculator is in the foreground.
    def active():
        return authorized() and (act_foreground()!=scope.target.hwnd or window_scope.input_stamp()==start_stamp)
    pipe=_Pipe(scope,active,cancel,time.monotonic()+max(1,min(10.5,timeout)))
    try:
        pipe.open() # validates Standard mode and the exact visible display, prior to clearing
        pipe.send({'button':'clearButton'})
        for char in expr:pipe.send({'button':BUTTONS[char]})
        error=None
        for _ in range(3):
            pipe.check()
            try:return display_number(pipe.send({'display':True}),expected)
            except ValueError as exc:error=exc;time.sleep(.08)
        raise error or ValueError('Нет корректного результата.')
    finally:pipe.close()

def act_foreground():
    import actions
    return actions.foreground()

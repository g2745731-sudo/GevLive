"""Verified single UIA navigation action; never sends global input."""
from __future__ import annotations
import base64,json,os,subprocess,time
from pathlib import Path
from gevlive_schema import routine_allowed
import actions
import window_scope

PS=r"""
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class GevNavGuard {
    [StructLayout(LayoutKind.Sequential)] public struct LAST { public uint size; public uint stamp; }
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LAST value);
    public static bool Check(long hwnd, uint stamp) {
        LAST v=new LAST();v.size=(uint)Marshal.SizeOf(typeof(LAST));
        return GetForegroundWindow().ToInt64()==hwnd && GetLastInputInfo(ref v) && v.stamp==stamp;
    }
}
'@
    $q=ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
    if(-not [GevNavGuard]::Check([int64]$q.hwnd,[uint32]$q.stamp)){throw 'foreground'}
    $A=[System.Windows.Automation.AutomationElement];$P=[System.Windows.Automation.PropertyCondition]
    $scope=[System.Windows.Automation.TreeScope]::Descendants
    $root=$A::FromHandle([IntPtr]([int64]$q.hwnd))
    if($null -eq $root -or $root.Current.ProcessId -ne [int]$q.pid){throw 'window'}
    $pw=[System.Windows.Automation.AndCondition]::new([System.Windows.Automation.Condition[]]@(
        $P::new($A::IsPasswordProperty,[bool]$true),$P::new($A::IsOffscreenProperty,[bool]$false)))
    if($null -ne $root.FindFirst($scope,$pw)){throw 'password'}
    if($q.kind -eq 'button' -and @('Zoom In','Zoom Out','Увеличить масштаб','Уменьшить масштаб') -ccontains [string]$q.label){
        $type=[System.Windows.Automation.ControlType]::Button
    } elseif($q.kind -eq 'tab' -and @('View','Preview','Timeline','Effects','Audio','Video','Color','Filters','Вид','Предпросмотр','Таймлайн','Эффекты','Аудио','Видео','Цвет','Фильтры') -ccontains [string]$q.label){
        $type=[System.Windows.Automation.ControlType]::TabItem
    } else {throw 'label'}
    $filter=[System.Windows.Automation.AndCondition]::new([System.Windows.Automation.Condition[]]@(
        $P::new($A::NameProperty,[string]$q.label),$P::new($A::ControlTypeProperty,$type),
        $P::new($A::ProcessIdProperty,[int]$q.pid),$P::new($A::IsPasswordProperty,[bool]$false),
        $P::new($A::IsOffscreenProperty,[bool]$false),$P::new($A::IsEnabledProperty,[bool]$true)))
    $found=$root.FindAll($scope,$filter)
    $match=@()
    for($i=0;$i -lt [Math]::Min($found.Count,64);$i++){
        $el=$found[$i];$r=$el.Current.BoundingRectangle
        $bx=@(($r.Left-$q.rect[0])/($q.rect[2]-$q.rect[0]),($r.Top-$q.rect[1])/($q.rect[3]-$q.rect[1]),
              ($r.Right-$q.rect[0])/($q.rect[2]-$q.rect[0]),($r.Bottom-$q.rect[1])/($q.rect[3]-$q.rect[1]))
        if($r.Width -le 0 -or $r.Height -le 0 -or $bx[0] -lt 0 -or $bx[1] -lt 0 -or $bx[2] -gt 1 -or $bx[3] -gt 1){continue}
        $same=$true
        for($j=0;$j -lt 4;$j++){if([Math]::Abs($bx[$j]-[double]$q.bbox[$j]) -gt .004){$same=$false}}
        if($same){$match+=@($el)}
    }
    if($found.Count -gt 64 -or $match.Count -ne 1){throw 'unique'}
    $item=$match[0]
    $runtime=@($item.GetRuntimeId())
    if($runtime.Count -eq 0 -or $runtime.Count -ne $q.runtime.Count){throw 'identity'}
    for($i=0;$i -lt $runtime.Count;$i++){if([int]$runtime[$i] -ne [int]$q.runtime[$i]){throw 'identity'}}
    if($item.Current.ProcessId -ne [int]$q.pid -or $item.Current.IsPassword -or $item.Current.IsOffscreen -or -not $item.Current.IsEnabled){throw 'changed'}
    $pattern=$null
    if($q.kind -eq 'tab'){
        if(-not $item.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pattern)){throw 'selection'}
        if(-not [GevNavGuard]::Check([int64]$q.hwnd,[uint32]$q.stamp)){throw 'input'}
        ([System.Windows.Automation.SelectionItemPattern]$pattern).Select()
    } else {
        if(-not $item.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$pattern)){throw 'invoke'}
        if(-not [GevNavGuard]::Check([int64]$q.hwnd,[uint32]$q.stamp)){throw 'input'}
        ([System.Windows.Automation.InvokePattern]$pattern).Invoke()
    }
    ConvertTo-Json -Compress @{ok=$true}
}
catch {ConvertTo-Json -Compress @{ok=$false}}
"""
ENC=base64.b64encode(PS.encode('utf-16le')).decode('ascii')

def invoke_navigation(target,identity,control,runtime_id,stamp,authorized,cancel,timeout=7):
    if not routine_allowed(control) or not isinstance(runtime_id,list) or not runtime_id or len(runtime_id)>64 or not all(type(n)==int for n in runtime_id):return False
    def valid():
        return not cancel.is_set() and authorized() and window_scope.input_stamp()==stamp and stamp is not None and \
            actions.foreground()==target.hwnd and window_scope.normal_target(target)==identity
    if not valid():return False
    data=json.dumps({'hwnd':target.hwnd,'pid':target.pid,'rect':target.rect,'stamp':stamp,
                     'label':control['label'],'kind':control['kind'],'bbox':control['bbox'],'runtime':runtime_id},ensure_ascii=True).encode('ascii')
    exe=Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
    proc=subprocess.Popen([str(exe),'-NoProfile','-NoLogo','-NonInteractive','-EncodedCommand',ENC],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,shell=False,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    end=time.monotonic()+max(1,min(float(timeout),9))
    try:
        while time.monotonic()<end:
            if not valid():return False
            try:
                out,_=proc.communicate(input=data,timeout=.075)
                if proc.returncode or len(out)>1024:return False
                return json.loads(out.decode('utf-8-sig')).get('ok') is True
            except subprocess.TimeoutExpired:data=None
        return False
    except (OSError,ValueError,AttributeError):return False
    finally:
        if proc.poll() is None:proc.kill();proc.communicate()

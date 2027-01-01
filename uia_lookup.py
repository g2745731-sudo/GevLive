"""Exact-name lookup in a caller-selected HWND via Windows UI Automation.
Read-only. No tree export, no Value/Password patterns and no clicks.
"""
from __future__ import annotations
import base64
import json
import math
import os
from pathlib import Path
import subprocess
import time

PS=r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $request=ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
    $A=[System.Windows.Automation.AutomationElement]
    $root=$A::FromHandle([IntPtr]([Int64]$request.hwnd))
    if ($null -eq $root -or $root.Current.ProcessId -ne [int]$request.pid) {
        ConvertTo-Json -Compress @{status='invalid'};exit
    }
    $P=[System.Windows.Automation.PropertyCondition]
    $conditions=[System.Windows.Automation.Condition[]]@(
        $P::new($A::NameProperty,[string]$request.name),
        $P::new($A::IsOffscreenProperty,[bool]$false),
        $P::new($A::IsEnabledProperty,[bool]$true),
        $P::new($A::IsPasswordProperty,[bool]$false),
        $P::new($A::ProcessIdProperty,[int]$request.pid),
        $P::new($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)
    )
    $filter=[System.Windows.Automation.AndCondition]::new($conditions)
    $result=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$filter)
    if ($result.Count -eq 0) { ConvertTo-Json -Compress @{status='none'};exit }
    if ($result.Count -ne 1) { ConvertTo-Json -Compress @{status='ambiguous'};exit }
    $item=$result[0]
    # Bounds only, from the uniquely matched, non-secret Button.
    if ($item.Current.IsPassword -or $item.Current.IsOffscreen -or -not $item.Current.IsEnabled) {
        ConvertTo-Json -Compress @{status='invalid'};exit
    }
    $r=$item.Current.BoundingRectangle
    ConvertTo-Json -Compress @{status='ok';bounds=@($r.Left,$r.Top,$r.Right,$r.Bottom)}
}
catch { ConvertTo-Json -Compress @{status='error'} }
"""
_SCRIPT=base64.b64encode(PS.encode('utf-16le')).decode('ascii')

def proposal(reply,rect):
    opts={'none':'Точная доступная кнопка не найдена. Попробуй другой текст или ИИ-подсказку.',
          'ambiguous':'Найдено несколько одинаковых кнопок. Ничего не выбрано; попробуй ИИ-подсказку.',
          'invalid':'Элемент или выбранное окно недоступны.',
          'error':'UI Automation недоступна для этого приложения. Попробуй ИИ-подсказку.'}
    if not isinstance(reply,dict):raise ValueError(opts['error'])
    if reply.get('status')!='ok':raise ValueError(opts.get(reply.get('status'),opts['error']))
    bounds=reply.get('bounds')
    if not isinstance(bounds,list) or len(bounds)!=4 or not all(
            isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v) for v in bounds):
        raise ValueError('Кнопка не имеет корректной видимой области.')
    l,t,r,b=rect; x0,y0,x1,y1=bounds
    if not (r>l+1 and b>t+1 and l<=x0<x1<=r and t<=y0<y1<=b):
        raise ValueError('Кнопка обрезана или находится вне области выбранного окна.')
    # Centre within a single stable selection. No input here.
    x=round((x0+x1-1)/2);y=round((y0+y1-1)/2)
    return {'action':'point','x':(x-l)/(r-l-1),'y':(y-t)/(b-t-1),
            'note':'Точное уникальное совпадение UI Automation. Проверь маркер перед подтверждением.'}

def lookup(hwnd,pid,name,rect,timeout=6.,cancel_event=None):
    if os.name!='nt':raise OSError('UI Automation доступна только в Windows.')
    if type(hwnd)!=int or type(pid)!=int or hwnd<=0 or pid<=0:raise ValueError('Выбранное окно недоступно.')
    if not isinstance(name,str) or not name.strip() or len(name)>160 or any(ord(c)<32 for c in name):
        raise ValueError('Введи точное короткое название кнопки, без описания задачи.')
    payload=json.dumps({'hwnd':hwnd,'pid':pid,'name':name},ensure_ascii=True).encode('ascii')
    exe=Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
    if cancel_event and cancel_event.is_set():raise ValueError('Поиск отменён.')
    process=subprocess.Popen([str(exe),'-NoProfile','-NoLogo','-NonInteractive','-EncodedCommand',_SCRIPT],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        shell=False,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    end=time.monotonic()+max(1.,min(float(timeout),10.))
    data=payload
    try:
        while True:
            if cancel_event and cancel_event.is_set():raise ValueError('Поиск отменён.')
            if time.monotonic()>=end:raise TimeoutError('UI Automation не ответила. Никакого действия не выполнено.')
            try:
                out,_=process.communicate(input=data,timeout=.1);break
            except subprocess.TimeoutExpired:data=None
        if process.returncode or len(out)>4096:raise ValueError('UI Automation не ответила корректно.')
        return proposal(json.loads(out.decode('utf-8-sig')),rect)
    finally:
        if process.poll() is None:
            process.kill();process.communicate()


# Conservative command vocabulary. Arbitrary UI labels can contain customer/file/account
# information, so the map asks UIA providers to match this fixed allowlist, not enumerate names.
SAFE_LABELS=(
    'OK','Ok','Cancel','Apply','Close','Next','Back','Finish','Save','Save As','Save as','Open','New','Delete','Remove',
    'Copy','Paste','Cut','Undo','Redo','Export','Import','Render','Play','Pause','Stop','Record','Search','Settings',
    'Preferences','Help','File','Edit','View','Tools','Window','About','Refresh','Zoom In','Zoom Out','Minimize','Maximize',
    'Restore','Select All','Clear','Yes','No','Browse','Add','Download','Upload','Send','Share','Print','Fit','Full Screen',
    'Home','Forward','Previous','Continue','Done','Project','New project','Timeline','Preview','Fullscreen','Menu',
    'Open file','Save project','Export video','New Project','Effects','Audio','Video','Color','Filters','Crop','Rotate',
    'ОК','Ок','Отмена','Применить','Закрыть','Далее','Назад','Готово','Сохранить','Сохранить как','Открыть',
    'Создать','Удалить','Убрать','Копировать','Вставить','Вырезать','Отменить','Повторить','Экспорт','Импорт',
    'Рендер','Воспроизвести','Пауза','Стоп','Запись','Поиск','Настройки','Параметры','Справка','Файл','Правка',
    'Вид','Инструменты','Окно','Обновить','Увеличить','Уменьшить','Свернуть','Развернуть','Восстановить','Выбрать всё',
    'Очистить','Да','Нет','Обзор','Добавить','Скачать','Загрузить','Отправить','Поделиться','Печать','Во весь экран',
    'Главная','Вперёд','Предыдущий','Продолжить','Проект','Новый проект','Монтаж','Таймлайн','Предпросмотр',
    'Меню','Открыть файл','Сохранить проект','Экспорт видео','Эффекты','Аудио','Видео','Цвет','Фильтры','Кадрировать',
    'Повернуть','Увеличить масштаб','Уменьшить масштаб','×','−','+','▶','⏸','■','…','⋯','☰',
)
_SAFE=set(SAFE_LABELS)
_KIND={'ControlType.Button':'button','ControlType.MenuItem':'menu',
       'ControlType.SplitButton':'split_button','ControlType.TabItem':'tab'}
MAP_LIMIT=32
_MAP_PS=r"""
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $request=ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
    $A=[System.Windows.Automation.AutomationElement]
    $root=$A::FromHandle([IntPtr]([Int64]$request.hwnd))
    if ($null -eq $root -or $root.Current.ProcessId -ne [int]$request.pid) {
        ConvertTo-Json -Compress @{status='invalid'};exit
    }
    $P=[System.Windows.Automation.PropertyCondition]
    $C=[System.Windows.Automation.ControlType]
    $nameConditions=[System.Windows.Automation.Condition[]]@(
        foreach($label in $request.labels){$P::new($A::NameProperty,[string]$label)}
    )
    $typeConditions=[System.Windows.Automation.Condition[]]@(
        foreach($type in @($C::Button,$C::MenuItem,$C::SplitButton,$C::TabItem)){$P::new($A::ControlTypeProperty,$type)}
    )
    $filter=[System.Windows.Automation.AndCondition]::new([System.Windows.Automation.Condition[]]@(
        [System.Windows.Automation.OrCondition]::new($nameConditions),
        [System.Windows.Automation.OrCondition]::new($typeConditions),
        $P::new($A::IsOffscreenProperty,[bool]$false),
        $P::new($A::IsEnabledProperty,[bool]$true),
        $P::new($A::IsPasswordProperty,[bool]$false),
        $P::new($A::ProcessIdProperty,[int]$request.pid)
    ))
    $found=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$filter)
    $controls=New-Object 'System.Collections.Generic.List[object]'
    $limit=[Math]::Min([int]$request.limit,64)
    $safe=[System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
    foreach($label in $request.labels){[void]$safe.Add([string]$label)}
    # Read only matches to fixed safe labels, never a whole interface/document or Value.
    for($i=0;$i -lt [Math]::Min($found.Count,$limit*2);$i++){
        $item=$found[$i]
        if ($item.Current.IsPassword -or $item.Current.IsOffscreen -or -not $item.Current.IsEnabled -or $item.Current.ProcessId -ne [int]$request.pid){continue}
        $label=$item.Current.Name
        if (-not $safe.Contains($label)){continue}
        $r=$item.Current.BoundingRectangle
        $runtime=@();try{$runtime=@($item.GetRuntimeId())}catch{}
        [void]$controls.Add(@{label=$label;kind=$item.Current.ControlType.ProgrammaticName;bounds=@($r.Left,$r.Top,$r.Right,$r.Bottom);runtime=$runtime})
        if ($controls.Count -ge $limit){break}
    }
    ConvertTo-Json -Compress -Depth 5 @{status='ok';items=$controls.ToArray();truncated=($found.Count -gt $limit)}
}
catch { ConvertTo-Json -Compress @{status='error'} }
"""
_MAP_SCRIPT=base64.b64encode(_MAP_PS.encode('utf-16le')).decode('ascii')

def map_reply(reply,rect):
    """Pure and conservative: whitelist, geometry and length checks, stable local IDs."""
    if not isinstance(reply,dict) or reply.get('status')!='ok':
        raise ValueError('Не удалось получить карту UI Automation выбранного окна.')
    items=reply.get('items')
    if not isinstance(items,list) or len(items)>MAP_LIMIT:raise ValueError('Некорректная карта UIA.')
    l,t,r,b=rect
    if r<=l+1 or b<=t+1:raise ValueError('Пустая область окна.')
    rows={}
    for v in items:
        if not isinstance(v,dict):continue
        label,kind,bounds=v.get('label'),v.get('kind'),v.get('bounds')
        if not isinstance(label,str) or label not in _SAFE or not isinstance(kind,str) or kind not in _KIND:continue
        if not isinstance(bounds,list) or len(bounds)!=4 or not all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in bounds):continue
        x0,y0,x1,y1=bounds
        if not (l<=x0<x1<=r and t<=y0<y1<=b):continue
        coords=(round((x0-l)/(r-l),3),round((y0-t)/(b-t),3),round((x1-l)/(r-l),3),round((y1-t)/(b-t),3))
        if coords[0]>=coords[2] or coords[1]>=coords[3]:continue
        key=(label,_KIND[kind],coords)
        rt=v.get('runtime')
        checked=tuple(rt) if isinstance(rt,list) and 1<=len(rt)<=64 and all(type(n)==int and -2**31<=n<2**31 for n in rt) else ()
        rows.setdefault(key,set()).add(checked)
    ordered=sorted(rows,key=lambda z:(z[2][1],z[2][0],z[0],z[1],z[2]))
    controls=[{'id':'c'+str(i),'label':label,'kind':kind,'bbox':list(bbox)} for i,(label,kind,bbox) in enumerate(ordered,1)]
    identities={}
    for c,key in zip(controls,ordered):
        # RuntimeId is an internal opaque guard, never exported to clients or models.
        if len(rows[key])==1:
            token=next(iter(rows[key]))
            if token:identities[c['id']]=list(token)
    return {'controls':controls,'identities':identities,'truncated':reply.get('truncated') is True}

def scan(hwnd,pid,rect,timeout=6.,cancel_event=None):
    if os.name!='nt' or type(hwnd)!=int or type(pid)!=int or hwnd<=0 or pid<=0:raise ValueError('Выбранное окно недоступно.')
    # Payload contains only the fixed generic dictionary, not the user's text or any screen pixels.
    data=json.dumps({'hwnd':hwnd,'pid':pid,'labels':SAFE_LABELS,'limit':MAP_LIMIT},ensure_ascii=True).encode('ascii')
    exe=Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
    if cancel_event and cancel_event.is_set():raise ValueError('Поиск отменён.')
    process=subprocess.Popen([str(exe),'-NoProfile','-NoLogo','-NonInteractive','-EncodedCommand',_MAP_SCRIPT],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        shell=False,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    end=time.monotonic()+max(1.,min(float(timeout),10.))
    try:
        while True:
            if cancel_event and cancel_event.is_set():raise ValueError('Поиск отменён.')
            if time.monotonic()>=end:raise TimeoutError('UI Automation не ответила.')
            try:
                out,_=process.communicate(input=data,timeout=.1);break
            except subprocess.TimeoutExpired:data=None
        if process.returncode or len(out)>20000:raise ValueError('UI Automation не ответила корректно.')
        # Windows PowerShell default stdout uses the process codepage. Force UTF-8 in script below.
        return map_reply(json.loads(out.decode('utf-8-sig')),rect)
    finally:
        if process.poll() is None:
            process.kill();process.communicate()

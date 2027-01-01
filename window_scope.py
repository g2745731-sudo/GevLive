"""Small, fail-closed Win32 identity checks for explicitly selected targets."""
from __future__ import annotations
from dataclasses import dataclass
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import actions as act

CALC_FAMILY='Microsoft.WindowsCalculator_8wekyb3d8bbwe'
DENY={'logonui.exe','consent.exe','credentialuibroker.exe','lockapp.exe','lsass.exe',
      'winlogon.exe','systemsettingsadminflows.exe','taskmgr.exe','wininit.exe'}

@dataclass(frozen=True)
class Identity:
    pid:int
    creation:int
    image:str
    package:str

@dataclass(frozen=True)
class CalculatorScope:
    target:act.Target
    root:Identity
    calculator:Identity

def default_desktop():
    if os.name!='nt':return False
    try:
        u=C.WinDLL('user32',use_last_error=True)
        u.OpenInputDesktop.argtypes=[W.DWORD,W.BOOL,W.DWORD];u.OpenInputDesktop.restype=W.HANDLE
        u.GetUserObjectInformationW.argtypes=[W.HANDLE,C.c_int,C.c_void_p,W.DWORD,C.POINTER(W.DWORD)]
        u.CloseDesktop.argtypes=[W.HANDLE]
        h=u.OpenInputDesktop(0,False,1)
        if not h:return False
        try:
            buf=C.create_unicode_buffer(128);needed=W.DWORD()
            return bool(u.GetUserObjectInformationW(h,2,buf,C.sizeof(buf),C.byref(needed))) and buf.value.lower()=='default'
        finally:u.CloseDesktop(h)
    except Exception:return False

def _token_info(process):
    k=C.WinDLL('kernel32',use_last_error=True);a=C.WinDLL('advapi32',use_last_error=True)
    a.OpenProcessToken.argtypes=[W.HANDLE,W.DWORD,C.POINTER(W.HANDLE)]
    a.GetTokenInformation.argtypes=[W.HANDLE,C.c_int,C.c_void_p,W.DWORD,C.POINTER(W.DWORD)]
    a.GetLengthSid.argtypes=[C.c_void_p];a.GetLengthSid.restype=W.DWORD
    k.CloseHandle.argtypes=[W.HANDLE]
    token=W.HANDLE()
    if not a.OpenProcessToken(process,8,C.byref(token)):return None
    try:
        elevated=W.DWORD();size=W.DWORD()
        if not a.GetTokenInformation(token,20,C.byref(elevated),C.sizeof(elevated),C.byref(size)):return None
        if elevated.value:return None
        length=W.DWORD();a.GetTokenInformation(token,1,None,0,C.byref(length))
        if not 0<length.value<8192:return None
        data=C.create_string_buffer(length.value)
        if not a.GetTokenInformation(token,1,data,length.value,C.byref(length)):return None
        sid=C.cast(data,C.POINTER(C.c_void_p))[0]
        n=a.GetLengthSid(sid)
        if not 0<n<512:return None
        return C.string_at(sid,n)
    finally:k.CloseHandle(token)

def identity(pid):
    """Only un-elevated same-user processes, verified through OS metadata, not window titles."""
    if os.name!='nt' or type(pid)!=int or pid<=0:return None
    k=C.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];k.OpenProcess.restype=W.HANDLE
    k.GetCurrentProcess.restype=W.HANDLE;k.CloseHandle.argtypes=[W.HANDLE]
    k.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)]
    k.GetProcessTimes.argtypes=[W.HANDLE,C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME)]
    h=k.OpenProcess(0x1000,False,pid)
    if not h:return None
    try:
        me=_token_info(k.GetCurrentProcess());other=_token_info(h)
        if me is None or other is None or me!=other:return None
        buf=C.create_unicode_buffer(32768);size=W.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(h,0,buf,C.byref(size)):return None
        image=buf.value
        if Path(image).name.lower() in DENY:return None
        times=[W.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h,*[C.byref(x) for x in times]):return None
        creation=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
        family=''
        try:
            gp=k.GetPackageFamilyName;gp.argtypes=[W.HANDLE,C.POINTER(W.UINT),W.LPWSTR];gp.restype=C.c_long
            n=W.UINT();code=gp(h,C.byref(n),None)
            if code==122 and 0<n.value<512:
                b=C.create_unicode_buffer(n.value)
                if gp(h,C.byref(n),b)==0:family=b.value
        except AttributeError:pass
        return Identity(pid,creation,image,family)
    except Exception:return None
    finally:k.CloseHandle(h)

def normal_target(target):
    if not target or not default_desktop() or act.target_info(target.hwnd)!=target:return None
    return identity(target.pid)

def _child_pids(hwnd):
    u=C.WinDLL('user32',use_last_error=True)
    u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
    ftype=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    pids=set()
    @ftype
    def visit(h,l):
        pid=W.DWORD();u.GetWindowThreadProcessId(h,C.byref(pid))
        if pid.value:pids.add(pid.value)
        return True
    u.EnumChildWindows.argtypes=[W.HWND,ftype,W.LPARAM]
    u.EnumChildWindows(hwnd,visit,0);return pids

def calculator_scope(target):
    root=normal_target(target)
    if not root:return None
    def is_calc(i):
        return i is not None and i.package.casefold()==CALC_FAMILY.casefold() and Path(i.image).name.casefold() in ('calculatorapp.exe','calculator.exe')
    if is_calc(root):return CalculatorScope(target,root,root)
    # Older UWP calculator is hosted in Microsoft's ApplicationFrameHost.
    sysroot=Path(os.environ.get('SystemRoot','C:/Windows'))
    if Path(root.image).resolve()!= (sysroot/'System32'/'ApplicationFrameHost.exe').resolve():return None
    matches=[]
    for pid in _child_pids(target.hwnd):
        if pid==root.pid:continue
        i=identity(pid)
        if is_calc(i):matches.append(i)
    if len(matches)!=1:return None
    return CalculatorScope(target,root,matches[0])
def calculator_valid(scope):
    return isinstance(scope,CalculatorScope) and calculator_scope(scope.target)==scope

def input_stamp():
    class Last(C.Structure):_fields_=[('cbSize',W.UINT),('dwTime',W.DWORD)]
    try:
        x=Last(C.sizeof(Last),0)
        if C.windll.user32.GetLastInputInfo(C.byref(x)):return int(x.dwTime)
    except Exception:pass
    return None

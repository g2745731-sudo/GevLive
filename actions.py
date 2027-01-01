"""GevLive: local one-shot input, only after an explicit hotkey confirmation."""
from dataclasses import dataclass
import math
import os
import threading
import queue
import time
import ctypes as C
from ctypes import wintypes as W

@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    title: str
    rect: tuple

def point_px(x, y, rect):
    if not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and 0<=v<=1 for v in (x,y)):
        raise ValueError('Неверные координаты.')
    l,t,r,b=rect
    if r<=l or b<=t: raise ValueError('Пустое окно.')
    return l+round(x*(r-l-1)), t+round(y*(b-t-1))

def validate_point(proposal, baseline, current, foreground, under_point, age):
    if not isinstance(proposal,dict) or proposal.get('action')!='point': raise ValueError('Нет предложения точки.')
    if baseline is None or current is None or baseline!=current: raise ValueError('Окно, заголовок или геометрия изменились. Нужен новый шаг.')
    if foreground!=current.hwnd or under_point!=current.hwnd: raise ValueError('Другое окно активно или перекрывает точку.')
    if not 0<=age<=0.8: raise ValueError('Нет свежего кадра. Повтори шаг.')
    return point_px(proposal.get('x'),proposal.get('y'),current.rect)

def frame_matches(original,current,x,y):
    from PIL import ImageChops,ImageStat
    if original.size!=current.size: return False
    w,h=original.size; px,py=point_px(x,y,(0,0,w,h))
    def diff(a,b,size):
        aa=a.convert('RGB').resize(size); bb=b.convert('RGB').resize(size)
        return max(ImageStat.Stat(ImageChops.difference(aa,bb)).mean)
    box=(max(0,px-18),max(0,py-18),min(w,px+19),min(h,py+19))
    return diff(original,current,(48,32))<8 and diff(original.crop(box),current.crop(box),(32,32))<6

def _u():
    if os.name!='nt': raise OSError('Требуется Windows.')
    return C.windll.user32

def dpi_aware():
    try:
        if _u().SetProcessDpiAwarenessContext(C.c_void_p(-4)): return
    except Exception: pass
    try: _u().SetProcessDPIAware()
    except Exception: pass

def target_info(hwnd):
    if not hwnd: return None
    u=_u(); hwnd=int(hwnd); win=W.HWND(hwnd); pid=W.DWORD(); u.GetWindowThreadProcessId(win,C.byref(pid))
    if not u.IsWindowVisible(win) or u.IsIconic(win) or not pid.value or pid.value==os.getpid():return None
    try:
        cloaked=W.DWORD(); res=C.windll.dwmapi.DwmGetWindowAttribute(win,14,C.byref(cloaked),C.sizeof(cloaked))
        if res==0 and cloaked.value:return None
    except Exception: pass
    count=u.GetWindowTextLengthW(win)
    if not count or count>8192:return None
    name=C.create_unicode_buffer(count+1);u.GetWindowTextW(win,name,len(name)); title=name.value.strip()
    if not title:return None
    rect=W.RECT()
    # FFmpeg gfxcapture capture_border=0 crops to the client rectangle.
    if not u.GetClientRect(win,C.byref(rect)):return None
    origin=W.POINT(rect.left,rect.top); limit=W.POINT(rect.right,rect.bottom)
    if not u.ClientToScreen(win,C.byref(origin)) or not u.ClientToScreen(win,C.byref(limit)):return None
    rect=W.RECT(origin.x,origin.y,limit.x,limit.y)
    if rect.right<=rect.left or rect.bottom<=rect.top:return None
    return Target(hwnd,pid.value,title,(rect.left,rect.top,rect.right,rect.bottom))

def windows():
    u=_u();result=[]
    cbtype=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    @cbtype
    def callback(h,unused):
        info=target_info(h)
        if info:result.append(info)
        return True
    u.EnumWindows(callback,0)
    return result

def top_at(x,y):
    u=_u();u.WindowFromPoint.argtypes=(W.POINT,);u.WindowFromPoint.restype=W.HWND
    u.GetAncestor.argtypes=(W.HWND,W.UINT);u.GetAncestor.restype=W.HWND
    h=u.WindowFromPoint(W.POINT(x,y)); return int(u.GetAncestor(h,2) or 0) if h else 0

def foreground():
    u=_u();u.GetForegroundWindow.restype=W.HWND;return int(u.GetForegroundWindow() or 0)

def busy_input():
    return any(_u().GetAsyncKeyState(k)&0x8000 for k in (1,2,4,5,6,16,17,18,91,92))

def dimensions_match(image,rect):
    # If renderer/OS differs on inclusion of window chrome, fail closed rather than clicking.
    w,h=image.size; rw,rh=rect[2]-rect[0],rect[3]-rect[1]
    return all(q>0 for q in (w,h,rw,rh))

def execute_point(target,x,y,kind):
    """One atomic move or move+left-click. Never queues additional actions."""
    if kind not in ('move','click'):raise ValueError('Недопустимое действие.')
    u=_u();point=point_px(x,y,target.rect)
    if busy_input() or u.GetAsyncKeyState(27)&0x8000:raise ValueError('Управление вернулось пользователю.')
    if target_info(target.hwnd)!=target or foreground()!=target.hwnd or top_at(*point)!=target.hwnd:raise ValueError('Окно в точке изменилось.')
    # Get physical pixel coordinates relative to the full virtual desktop, including negative origins.
    vx,vy,vw,vh=(u.GetSystemMetrics(n) for n in (76,77,78,79))
    if vw<1 or vh<1 or not(vx<=point[0]<vx+vw and vy<=point[1]<vy+vh):raise ValueError('Точка вне экрана.')
    class MI(C.Structure):_fields_=[('dx',W.LONG),('dy',W.LONG),('mouseData',W.DWORD),('dwFlags',W.DWORD),('time',W.DWORD),('extra',C.c_size_t)]
    class EU(C.Union):_fields_=[('mi',MI)]
    class INPUT(C.Structure):_fields_=[('type',W.DWORD),('u',EU)]
    # Pixel centers in the [0,65536) absolute grid.
    nx=min(65535,int((point[0]-vx+.5)*65536/vw));ny=min(65535,int((point[1]-vy+.5)*65536/vh))
    def packet(flags,dx=0,dy=0): return INPUT(0,EU(MI(dx,dy,0,flags,0,0)))
    data=[packet(0x0001|0x8000|0x4000,nx,ny)]
    if kind=='click':data.extend((packet(0x0002),packet(0x0004)))
    arr=(INPUT*len(data))(*data)
    if u.SendInput(len(arr),arr,C.sizeof(INPUT))!=len(data):
        raise OSError('Windows не приняла все события. Проверь результат; повтор не выполнялся.')

class ConfirmKey:
    """Temporary F8 + Esc handler only during an armed action. No keyboard capture/log."""
    def __init__(self):
        self.events=queue.Queue();self.cancel=threading.Event();self.t=threading.Thread(target=self._run,daemon=True);self.t.start()
    def close(self):self.cancel.set()
    def _run(self):
        u=_u(); registered=[]
        try:
            for idx,vk in ((22129,0x77),(22130,27)):
                if not u.RegisterHotKey(None,idx,0x4000,vk):
                    self.events.put('unavailable');return
                registered.append(idx)
            self.events.put('armed')
            msg=W.MSG()
            while not self.cancel.wait(.008):
                while u.PeekMessageW(C.byref(msg),None,0x312,0x312,1):
                    if msg.wParam in registered:
                        self.events.put('confirm' if msg.wParam==22129 else 'stop');return
        finally:
            for idx in registered:u.UnregisterHotKey(None,idx)

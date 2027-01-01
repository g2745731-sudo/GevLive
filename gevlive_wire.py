"""GevLive local Windows transport: volatile discovery + message-mode named pipe.

Starts nothing at import. No TCP, pickle, clipboard, files, screen or input APIs.
Local-only pipe, one instance. All server-side pipe operations use NOWAIT.
"""
from __future__ import annotations
import ctypes as C, json, os, re, time
from ctypes import wintypes as W
from gevlive_schema import client_result
from calculator_contract import normalize_expression,REQUEST_SECONDS

LIMIT = 16384
def pack(obj):
    raw=json.dumps(obj,ensure_ascii=True,allow_nan=False,separators=(',',':')).encode('ascii')
    if len(raw)>LIMIT: raise ValueError('overflow')
    return raw

if os.name=='nt':
    K=C.WinDLL('kernel32',use_last_error=True)
    D=C.WinDLL('crypt32',use_last_error=True)
    H=W.HANDLE; P=C.c_void_p; DW=W.DWORD; PD=C.POINTER(DW); B=W.BOOL; STR=W.LPCWSTR
    def bind(lib,name,result,*args):
        f=getattr(lib,name); f.argtypes=args; f.restype=result; return f
    close=bind(K,'CloseHandle',B,H)
    disc=bind(K,'DisconnectNamedPipe',B,H)
    pipe=bind(K,'CreateNamedPipeW',H,STR,DW,DW,DW,DW,DW,DW,P)
    connect=bind(K,'ConnectNamedPipe',B,H,P)
    file=bind(K,'CreateFileW',H,STR,DW,DW,P,DW,DW,H)
    mode=bind(K,'SetNamedPipeHandleState',B,H,PD,PD,PD)
    rd=bind(K,'ReadFile',B,H,P,DW,PD,P)
    wr=bind(K,'WriteFile',B,H,P,DW,PD,P)
    make=bind(K,'CreateFileMappingW',H,H,P,DW,DW,DW,STR)
    mapping=bind(K,'OpenFileMappingW',H,DW,B,STR)
    view=bind(K,'MapViewOfFile',P,H,DW,DW,DW,C.c_size_t)
    unview=bind(K,'UnmapViewOfFile',B,P)
    free=bind(K,'LocalFree',P,P)
    class Blob(C.Structure):
        _fields_=[('size', DW),('data',P)]
    PB=C.POINTER(Blob)
    protect=bind(D,'CryptProtectData',B,PB,STR,PB,P,P,DW,PB)
    unprotect=bind(D,'CryptUnprotectData',B,PB,P,PB,P,P,DW,PB)
    mk_event=bind(K,'CreateEventW',H,P,B,B,STR)
    open_event=bind(K,'OpenEventW',H,DW,B,STR)
    signal=bind(K,'SetEvent',B,H)
    wait_handle=bind(K,'WaitForSingleObject',DW,H,DW)
    INVALID=C.c_void_p(-1).value

def name():
    scope=os.getenv('GEVLIVE_SYNTHETIC_NAMESPACE','')
    if scope and not re.fullmatch(r'[a-f0-9]{24}',scope): raise ValueError('bad test namespace')
    return 'Local\\GevLive.Semantic.v1'+('.test.'+scope if scope else '')

def dpapi(raw,enc):
    data=C.create_string_buffer(raw); b=Blob(len(raw),C.cast(data,P)); out=Blob()
    f=protect if enc else unprotect
    if not f(C.byref(b),None,None,None,None,1,C.byref(out)):
        raise OSError('Session ticket unavailable')
    try: return C.string_at(out.data,out.size)
    finally: free(out.data)

MAPSIZE=4096
class Ticket:
    """A DPAPI current-user ticket exists in Windows session RAM only."""
    def __init__(self,token,endpoint):
        self.h=None; self.p=None
        raw=dpapi(pack({'token':token,'endpoint':endpoint}),True)
        if len(raw)>MAPSIZE-4:raise ValueError('overflow')
        C.set_last_error(0)
        self.h=make(INVALID,None,4,0,MAPSIZE,name()); err=C.get_last_error()
        if not self.h or err==183:
            if self.h: close(self.h)
            self.h=None
            raise OSError('Another session is active or discovery is unavailable')
        try:
            self.p=view(self.h,2,0,0,MAPSIZE)
            if not self.p:raise OSError('Local map unavailable')
            C.memmove(self.p+4,raw,len(raw)); C.memmove(self.p,len(raw).to_bytes(4,'little'),4)
        except Exception:
            self.dispose(); raise
    def dispose(self):
        if self.p:
            C.memset(self.p,0,MAPSIZE);unview(self.p);self.p=None
        if self.h:close(self.h);self.h=None

def get_ticket():
    h=mapping(4,False,name())
    if not h: raise OSError('disabled')
    try:
        p=view(h,4,0,0,MAPSIZE)
        if not p:raise OSError('disabled')
        try:
            n=int.from_bytes(C.string_at(p,4),'little')
            if not 1<=n<=MAPSIZE-4:raise OSError('disabled')
            blob=C.string_at(p+4,n)
        finally:unview(p)
    finally:close(h)
    t=json.loads(dpapi(blob,False))
    if not isinstance(t,dict) or not re.fullmatch('[a-f0-9]{64}',t.get('token','')) or not re.fullmatch('[a-f0-9]{32}',t.get('endpoint','')):raise ValueError('Invalid session ticket')
    return t

def path(endpoint):
    if not re.fullmatch('[a-f0-9]{32}',endpoint):raise ValueError('Invalid endpoint')
    return '\\\\.\\pipe\\GevLive.Semantic.'+endpoint

def listen(endpoint):
    # PIPE_ACCESS_DUPLEX | FIRST_PIPE_INSTANCE; MESSAGE | READMODE_MESSAGE | NOWAIT | REJECT_REMOTE_CLIENTS.
    h=pipe(path(endpoint),0x80003,0x0f,1,LIMIT,LIMIT,200,None)
    if h in (0,None,INVALID):raise OSError('Local pipe unavailable')
    return h

def next_connection(h):
    if connect(h,None):return True
    e=C.get_last_error()
    if e==535:return True
    if e in (536,231):return False
    if e in (232,233):disc(h);return False
    raise OSError('Local pipe unavailable')

def read(h,deadline,stop=None):
    buf=C.create_string_buffer(LIMIT); n=DW()
    while time.monotonic()<deadline and not (stop and stop.is_set()):
        if rd(h,buf,LIMIT,C.byref(n),None):
            if not n.value:raise OSError('Disconnected')
            return buf.raw[:n.value]
        if C.get_last_error()!=232:raise OSError('Invalid or disconnected pipe')
        time.sleep(.01)
    raise TimeoutError('Local pipe timed out')

def write(h,data):
    if not data or len(data)>LIMIT:raise ValueError('Message size')
    n=DW()
    if not wr(h,data,len(data),C.byref(n),None) or n.value!=len(data):
        raise OSError('Local pipe busy')

def request(op,args):
    try:
        if os.name!='nt':raise OSError('Windows only')
        t=get_ticket()
        deadline=time.monotonic()+1.5
        h=INVALID
        while time.monotonic()<deadline:
            # SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, no impersonation.
            h=file(path(t['endpoint']),0xC0000000,0,None,3,0x00110000,None)
            if h not in (0,None,INVALID):break
            if C.get_last_error()!=231:raise OSError('disabled')
            time.sleep(.02)
        if h in (0,None,INVALID):raise OSError('busy')
        try:
            flags=DW(3) # MESSAGE read mode | NOWAIT
            if not mode(h,C.byref(flags),None,None):raise OSError('mode')
            write(h,pack({'key':t['token'],'op':op,'args':args}))
            out=json.loads(read(h,time.monotonic()+1.5))
            try:write(h,b'ACK')
            except OSError:pass
            return client_result(out,op)
        finally:close(h)
    except (OSError,ValueError,KeyError,TypeError,RecursionError):
        return {'ok':False,'error':'No active local sharing session. In GevLive select a window, enable its map and allow local agent access.'}

def event_name(endpoint,generation):
    if not re.fullmatch('[a-f0-9]{32}',endpoint) or not re.fullmatch('[a-f0-9]{16}',generation):raise ValueError('Invalid generation')
    return 'Local\\GevLive.Change.'+endpoint+'.'+generation

def change_after(generation,seconds):
    """Wait on kernel events, not a fast polling loop. Revocation also signals."""
    if not isinstance(generation,str) or not re.fullmatch('[a-f0-9]{16}',generation) or type(seconds)!=int or not 1<=seconds<=15:
        return {'ok':False,'error':'Expected current generation and timeout 1..15 seconds'}
    end=time.monotonic()+seconds
    while True:
        out=request('map',{})
        if not out.get('ok') or out.get('generation')!=generation:return out
        remaining=end-time.monotonic()
        if remaining<=0:return {'ok':True,'changed':False,'generation':generation}
        try:
            t=get_ticket(); ev=open_event(0x00100000,False,event_name(t['endpoint'],generation))
            if not ev: # revision rotated between snapshot and OpenEvent
                time.sleep(min(.15,remaining));continue
            try:
                # Revalidate at least every two seconds in case the GUI process was killed
                # or stopped refreshing (freshness TTL applies to unchanged controls too).
                ret=wait_handle(ev,max(1,int(min(2.,remaining)*1000)))
                if ret not in (0,258):raise OSError('Local event unavailable')
            finally:close(ev)
        except (OSError,ValueError,KeyError):return {'ok':False,'error':'Local sharing ended'}

def wait_action(name,args):
    """Bounded synchronous caller; GUI worker/bridge never blocks awaiting this client.
    The internal ticket is a random request id, never an input or execution handle.
    """
    if name not in ('calc','routine'):return {'ok':False,'error':'Invalid action'}
    if name=='calc':
        try:args={'expression':normalize_expression(args['expression'])}
        except (ValueError,TypeError,KeyError):return {'ok':False,'error':'Invalid arithmetic expression'}
    out=request(name+'_submit',args)
    if not out.get('ok'):return out
    ident=out['id']
    end=time.monotonic()+REQUEST_SECONDS
    while time.monotonic()<end:
        time.sleep(.15)
        out=request(name+'_status',{'id':ident})
        if not out.get('ok') or out.get('status')!=('calculator_pending' if name=='calc' else 'routine_pending'):
            return out
    return {'ok':False,'error':'Outcome unconfirmed; do not automatically retry'}

"""Only a verified, opt-in, packaged local vision server. No outside API, no frame files.
Stop is nonblocking. A Windows job object kills the exact child on parent exit/crash."""
from __future__ import annotations
import atexit, base64, ctypes, functools, hashlib, http.client, json, os, re, secrets, socket, subprocess, threading, time
from ctypes import wintypes
from pathlib import Path

from runtime_paths import ROOT
DIR=ROOT/"local_vision"
EXE=DIR/"llama-b13880"/"llama-server.exe"
SHA="128cb7e70209b5f335686fce551e21197f1f22ee85c9e483c382b8133c7b206a"
WEIGHTS=DIR/"Qwen3-VL-2B-Instruct-Q8_0.gguf"
PROJECTOR=DIR/"mmproj-Qwen3-VL-2B-Instruct-Q8_0.gguf"
PROFILE=ROOT/"Qwen3-VL-local.json"
_POINT={"type":"object","properties":{"action":{"const":"point"},"x":{"type":"number"},"y":{"type":"number"},"note":{"type":"string"}},"required":["action","x","y","note"],"additionalProperties":False}
_OTHER={"type":"object","properties":{"action":{"enum":["wait","done"]},"note":{"type":"string"}},"required":["action","note"],"additionalProperties":False}
_SCHEMA={"anyOf":[_POINT,_OTHER]}
_LOCK=threading.RLock()
_LIVE=None

class WarmError(RuntimeError): pass

def _job(proc):
    """KILL_ON_JOB_CLOSE: no orphan daemon, even on a hard GUI crash."""
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR]; k.CreateJobObjectW.restype=wintypes.HANDLE
    k.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD];k.SetInformationJobObject.restype=wintypes.BOOL
    k.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE];k.AssignProcessToJobObject.restype=wintypes.BOOL
    k.CloseHandle.argtypes=[wintypes.HANDLE];k.CloseHandle.restype=wintypes.BOOL
    class BASIC(ctypes.Structure):
        _fields_=[("user",ctypes.c_int64),("job",ctypes.c_int64),("flags",wintypes.DWORD),
            ("minws",ctypes.c_size_t),("maxws",ctypes.c_size_t),("active",wintypes.DWORD),
            ("affinity",ctypes.c_size_t),("priority",wintypes.DWORD),("class_",wintypes.DWORD)]
    class IO(ctypes.Structure):
        _fields_=[(n,ctypes.c_uint64) for n in ("ro","wo","oo","rb","wb","ob")]
    class EXT(ctypes.Structure):
        _fields_=[("basic",BASIC),("io",IO),("processMem",ctypes.c_size_t),
            ("jobMem",ctypes.c_size_t),("peakProcessMem",ctypes.c_size_t),("peakJobMem",ctypes.c_size_t)]
    h=k.CreateJobObjectW(None,None);info=EXT();info.basic.flags=0x2000
    if not h:raise WarmError("Не удалось создать ограничитель фонового процесса.")
    if not (k.SetInformationJobObject(h,9,ctypes.byref(info),ctypes.sizeof(info))
            and k.AssignProcessToJobObject(h,wintypes.HANDLE(int(proc._handle)))):
        k.CloseHandle(h);raise WarmError("Windows не разрешила безопасно привязать модель к приложению.")
    return lambda:k.CloseHandle(h)

def _dispose(live):
    if live:
        proc,close,*_=live
        if proc.poll() is None:
            try:proc.terminate()
            except OSError:pass
        close()

def stop_local_model():
    global _LIVE
    with _LOCK:
        old,_LIVE=_LIVE,None
        _dispose(old)
atexit.register(stop_local_model)

def _canceled(event):
    if event is not None and event.is_set():raise WarmError("Запрос отменён.")
def _rpc(port,key,path,data,timeout):
    con=http.client.HTTPConnection("127.0.0.1",port,timeout=max(0.15,timeout))
    try:
        body=None if data is None else json.dumps(data,ensure_ascii=False).encode("utf-8")
        con.request("GET" if body is None else "POST",path,body=body,headers={
            "Authorization":"Bearer "+key,"Content-Type":"application/json","Connection":"close"})
        r=con.getresponse(); out=r.read(1_000_001)
        if len(out)>1_000_000:raise WarmError("Слишком большой ответ локальной модели.")
        return r.status, json.loads(out)
    finally:con.close()

@functools.lru_cache(maxsize=1)
def _device():
    # On hybrid laptops Vulkan0 is often the integrated display adapter, not the fast GPU.
    if not EXE.is_file() or hashlib.sha256(EXE.read_bytes()).hexdigest()!=SHA:
        raise WarmError("Проверка файла локального Vulkan-движка не прошла.")
    try:
        raw=subprocess.run([str(EXE),"--list-devices"],cwd=EXE.parent,shell=False,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
            timeout=8).stdout.decode(errors="replace")
    except (OSError,subprocess.TimeoutExpired):return None
    options=[]
    for line in raw.splitlines():
        m=re.match(r"\s*(Vulkan\d+):\s*(.+?)\s*\((\d+) MiB,",line,re.I)
        if m:
            dev,title,total=m.groups();low=title.lower()
            discrete=("nvidia" in low or "intel arc" in low or ("radeon" in low and "rx " in low))
            if discrete:options.append((int(total),dev))
    return max(options)[1] if options else None

def _open(event):
    global _LIVE
    _canceled(event)
    with _LOCK:
        if _LIVE and _LIVE[0].poll() is None:return _LIVE
    device=_device() # bounded read-only probe, outside lock so Stop never waits on it
    with _LOCK:
        _canceled(event)
        if _LIVE and _LIVE[0].poll() is None:return _LIVE
        if _LIVE: _dispose(_LIVE);_LIVE=None
        # Bind only the known installed weights and runtime; arbitrary executables are not silently started.
        if not (EXE.is_file() and WEIGHTS.is_file() and PROJECTOR.is_file() and
                hashlib.sha256(EXE.read_bytes()).hexdigest()==SHA):
            raise WarmError("Файлы локального комплекта Qwen не прошли проверку.")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        key=secrets.token_urlsafe(32);alias="gev-"+secrets.token_hex(12)
        args=[str(EXE),"-m",str(WEIGHTS),"--mmproj",str(PROJECTOR),"-ngl","99","-c","4096",
            "--parallel","1","--host","127.0.0.1","--port",str(port),"--api-key",key,"--alias",alias,
            "--offline","--no-webui","--no-slots","--no-warmup","--no-cache-prompt","--log-disable"]
        if device:args.extend(["--device",device,"--mmproj-device",device])
        env={k:v for k,v in os.environ.items() if not k.upper().startswith(("LLAMA_","HF_","GGML_RPC"))}
        env.update({"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1"})
        _canceled(event)
        proc=subprocess.Popen(args,shell=False,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,cwd=EXE.parent,env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try: close=_job(proc)
        except Exception:
            proc.terminate();raise
        _LIVE=(proc,close,port,key,alias)
        return _LIVE

def request(guide,instruction,image,timeout,event=None,*,schema=None):
    end=time.monotonic()+timeout
    proc,_,port,key,alias=_open(event)
    while time.monotonic()<end:
        _canceled(event)
        if proc.poll() is not None:raise WarmError("Локальный процесс модели завершён. Если это не Стоп, проверьте доступную видеопамять.")
        try:
            hs,state=_rpc(port,key,"/health",None,min(1.0,end-time.monotonic()))
            if hs==503:
                time.sleep(.12);continue
            if hs!=200 or state.get("status")!="ok":raise WarmError("Локальный сервер не подтвердил готовность. Кадр не передан.")
            status,info=_rpc(port,key,"/v1/models",None,min(1.0,end-time.monotonic()))
            if status==200 and any(m.get("id")==alias or alias in (m.get("aliases") or []) for m in (info.get("data") or [])):break
            if status not in (200,503):raise WarmError("Не удалось подтвердить локальный сервер. Кадр не передан.")
        except (OSError,ValueError,http.client.HTTPException): pass
        time.sleep(.12)
    else:raise WarmError("Модель не успела загрузиться. Повторите попытку.")
    _canceled(event)
    if proc.poll() is not None:raise WarmError("Локальный сервер уже остановлен.")
    content=instruction if image is None else [
        {"type":"image_url","image_url":{"url":"data:image/png;base64,"+base64.b64encode(image).decode("ascii")}},
        {"type":"text","text":instruction}]
    payload={"model":alias,"messages":[{"role":"system","content":guide},{"role":"user","content":content}],
        "temperature":0,"max_tokens":100,"stream":False,
        "response_format":{"type":"json_object","schema":schema or _SCHEMA},"cache_prompt":False,
        "chat_template_kwargs":{"enable_thinking":False},"reasoning_effort":"none"}
    try:status,reply=_rpc(port,key,"/v1/chat/completions",payload,end-time.monotonic())
    except (OSError,ValueError,http.client.HTTPException) as exc:
        _canceled(event)
        raise WarmError("Локальная модель не ответила вовремя или была остановлена.") from exc
    _canceled(event)
    if status!=200:raise WarmError(f"Локальная модель вернула ошибку HTTP {status}.")
    try:return reply["choices"][0]["message"]["content"]
    except (KeyError,IndexError,TypeError) as exc:raise WarmError("Не удалось разобрать ответ локальной модели.") from exc

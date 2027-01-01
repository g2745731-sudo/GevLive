"""Read-only on-disk status of the optional packaged vision kit. No downloads."""
from pathlib import Path
import json
import re
from setup_local_vision import ARCH, WEIGHTS

from runtime_paths import ROOT
FILES={ARCH[0]:ARCH[2],**{name:size for name,size,_ in WEIGHTS}}
TOTAL=sum(FILES.values())

def downloaded(sizes:dict[str,int],runtime_ready=False)->int:
    """Count only manifest files. Range chunks never overlap committed bytes."""
    total=0
    for name,expected in FILES.items():
        if name==ARCH[0] and runtime_ready:
            total+=expected;continue
        if name in sizes:
            total+=max(0,min(expected,sizes[name]));continue
        committed=max(0,min(expected,sizes.get(name+'.part',0)))
        # The installer may be assembling blocks while we inspect them.
        # Use a union of ranges, clipping each at the size already assembled.
        segments=[]
        pat=re.compile(re.escape(name+'.part')+r'\.range-(\d+)-(\d+)(?:\.partial)?$')
        for path,size in sizes.items():
            m=pat.fullmatch(path)
            if m is None:continue
            start,end=map(int,m.groups())
            if not 0<=start<=end<expected:continue
            end=min(end+1,start+max(0,size));start=max(committed,start)
            if start<end:segments.append((start,end))
        n=committed;covered=committed
        for start,end in sorted(segments):
            n+=max(0,end-max(covered,start));covered=max(covered,end)
        total+=min(expected,n)
    return min(TOTAL,max(0,total))

def inspect(root=ROOT):
    """Status is ready after installer emits its completion profile, with expected paths/sizes.
    We don't hash 2 GB on every poll; integrity of completed files is checked by installer.
    """
    local=root/'local_vision';runtime=local/'llama-b13880';profile=root/'Qwen3-VL-local.json'
    sizes={}
    try:
        for p in local.iterdir():
            if not any(p.name==n or p.name.startswith(n+'.part') for n in FILES):continue
            try:
                if p.is_file():
                    if p.name.endswith('.part') or p.name.endswith('.partial'):
                        with p.open('rb') as f:sizes[p.name]=f.seek(0,2)
                    elif not p.name.endswith('.header'):sizes[p.name]=p.stat().st_size
            except OSError:pass # Atomic rename between listing and stat is normal.
    except OSError:pass
    verified=False;ready=False
    try:
        verified=((runtime/'.verified').read_text(encoding='utf-8-sig').strip()==ARCH[3] and
                  (runtime/'llama-server.exe').is_file() and (runtime/'llama-mtmd-cli.exe').is_file())
        if verified and all(sizes.get(n)==z for n,z,_ in WEIGHTS):
            payload=json.loads(profile.read_text(encoding='utf-8-sig'))
            expected={'executable':runtime/'llama-mtmd-cli.exe','weights':local/WEIGHTS[0][0],'projector':local/WEIGHTS[1][0]}
            def matches(value,want):
                if not isinstance(value,str) or not value or value.startswith(('\\\\','//')):return False
                path=Path(value)
                if path.is_absolute():return path.resolve()==want.resolve()
                if path.drive or path.root or '..' in path.parts:return False
                return (root/path).resolve()==want.resolve()
            ready=(isinstance(payload,dict) and set(payload)=={'backend',*expected} and
                   payload.get('backend')=='llama-mtmd-cli' and
                   all(matches(payload[k],v) for k,v in expected.items()))
    except (OSError,ValueError,TypeError,KeyError):pass
    return {'downloaded':downloaded(sizes,verified),'total':TOTAL,'ready':ready}

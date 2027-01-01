"""Portable local vision kit installer. Pinned public release, hashes checked. No executable is started."""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, subprocess, tempfile, zipfile
from pathlib import Path

from runtime_paths import ROOT
DIR=ROOT/"local_vision"
BASE="https://huggingface.co/ggml-org/Qwen3-VL-2B-Instruct-GGUF/resolve/ea6a11058182570be6436b9a2e4ee7f7b49f908d/"
ARCH=("llama-b13880-bin-win-vulkan-x64.zip","https://github.com/ggml-org/llama.cpp/releases/download/b13880/llama-b13880-bin-win-vulkan-x64.zip",31274323,"7cdfd16bd222b31295d97ef27154d55a0604b097fa6231e773dd00152900b95a")
WEIGHTS=[
("Qwen3-VL-2B-Instruct-Q8_0.gguf",1834427296,"b7802e29f71a9e5b5e3f83f613df898a2204342dcea71a231ea501d481813c39"),
("mmproj-Qwen3-VL-2B-Instruct-Q8_0.gguf",445053056,"69066c8f279ec85ff48ab4059f6ebba0d2932ca57667f2bbdac7d9805bca9e7b")]
import concurrent.futures as futures
import re, time
def fetch_ranges(curl, url, part, size):
    """4 ordinary HTTPS byte ranges; verify Content-Range/length and final object digest."""
    step=16*1024*1024
    part.touch(exist_ok=True)
    start=part.stat().st_size
    if start>size:raise RuntimeError("Oversize partial file; cannot resume.")
    ranges=[(i,min(size-1,i+step-1)) for i in range(start,size,step)]
    def chunk(ab):
        a,b=ab
        name=f"{part.name}.range-{a}-{b}"
        dest=part.parent/name
        if dest.exists() and dest.stat().st_size==b-a+1:return a,dest
        tmp=dest.with_name(name+".partial")
        header=dest.with_name(name+".header")
        try:
            for attempt in range(2):
                cp=subprocess.run([str(curl),"-f","-L","--silent","--show-error","--proto","=https",
                    "--proto-redir","=https","--connect-timeout","15","--speed-limit","8192","--speed-time","30",
                    "--max-time","150","--range",f"{a}-{b}","--max-filesize",str(b-a+1),"-D",str(header),
                    "-o",str(tmp),url+f"?download=true&segment={a}-{b}"],check=False)
                hdr=header.read_text(encoding="latin-1") if header.exists() else ""
                found=re.findall(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$",hdr)
                if cp.returncode==0 and found and tuple(map(int,found[-1]))==(a,b,size) and tmp.stat().st_size==b-a+1:
                    os.replace(tmp,dest)
                    return a,dest
                if attempt==0:time.sleep(0.5)
            raise RuntimeError(f"Range {a}-{b} failed; valid completed ranges are retained.")
        finally:
            if tmp.is_file():tmp.unlink()
            if header.is_file():header.unlink()
    # A small ordered window limits transient storage to 64 MiB on a delayed first block.
    with futures.ThreadPoolExecutor(max_workers=4) as pool, part.open("ab") as out:
        for i in range(0,len(ranges),4):
            group=ranges[i:i+4]
            pending=[pool.submit(chunk,pair) for pair in group]
            for fut in pending:
                a,dest=fut.result()
                if out.tell()!=a:raise RuntimeError("Range sequence error")
                with dest.open("rb") as src:shutil.copyfileobj(src,out,1024*1024)
                out.flush()
                dest.unlink()
            print(f"Download {out.tell():,}/{size:,} bytes",flush=True)

def digest(p):
    with p.open("rb") as f:
        h=hashlib.sha256()
        for chunk in iter(lambda:f.read(4*1024*1024),b""): h.update(chunk)
    return h.hexdigest()
def fetch(name,url,size,sha):
    dst=DIR/name
    if dst.exists():
        if dst.stat().st_size==size and digest(dst)==sha: return dst
        raise RuntimeError("Existing file differs; no replacement: "+str(dst))
    part=DIR/(name+".part")
    print("Downloading",name,"/ size",size,flush=True)
    curl=Path(os.environ["SystemRoot"])/"System32"/"curl.exe"
    # No external scripts. Download to a named partial, then verify before exposing as complete.
    if size>100_000_000:
        fetch_ranges(curl,url,part,size)
    else:
        cp=subprocess.run([str(curl),"-f","-L","--silent","--show-error","--proto","=https",
            "--proto-redir","=https","--connect-timeout","15","--speed-limit","8192","--speed-time","30",
            "--max-time","180","--max-filesize",str(size),"-C","-","-o",str(part),url],check=False)
        if cp.returncode: raise RuntimeError("Download incomplete; rerun to resume.")
    if part.stat().st_size!=size or digest(part)!=sha:
        raise RuntimeError("Size/hash mismatch. Partial was not used: "+str(part))
    os.replace(part,dst);print("SHA-256 OK:",name,flush=True);return dst
def run(stage):
    DIR.mkdir(parents=True,exist_ok=True)
    archive=fetch(*ARCH)
    rt=DIR/"llama-b13880";rt.mkdir(exist_ok=True)
    if not (rt/".verified").is_file():
        with zipfile.ZipFile(archive) as z:
            infos=z.infolist()
            if sum(x.file_size for x in infos)>800_000_000: raise RuntimeError("Oversize archive")
            for info in infos:
                if info.is_dir(): continue
                rel=Path(info.filename)
                if rel.is_absolute() or rel.drive or ".." in rel.parts: raise RuntimeError("Invalid archive entry")
                out=rt/rel
                if rt.resolve() not in out.resolve().parents: raise RuntimeError("Invalid archive path")
                out.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as src,out.open("wb") as dest: shutil.copyfileobj(src,dest)
        (rt/".verified").write_text(ARCH[-1])
    tools=list(rt.rglob("llama-mtmd-cli.exe"))
    if len(tools)!=1:
        raise RuntimeError("Expected llama-mtmd-cli.exe not found. No model files downloaded.")
    print("Runtime:",tools[0],flush=True)
    if stage=="runtime":return
    vals=[fetch(n,BASE+n,sz,sha) for n,sz,sha in WEIGHTS]
    f=ROOT/"Qwen3-VL-local.json"
    f.write_text(json.dumps({"backend":"llama-mtmd-cli","executable":tools[0].relative_to(ROOT).as_posix(),
        "weights":vals[0].relative_to(ROOT).as_posix(),"projector":vals[1].relative_to(ROOT).as_posix()},indent=2),encoding="utf-8")
    # Explicit server-free alternative; the GUI never auto-selects this profile.
    (ROOT/"Qwen3-VL-cli-only.json").write_text(f.read_text(encoding="utf-8"),encoding="utf-8")
    print("Local profile ready:",f,flush=True)
if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Download a local ~2.31 GB vision kit. Nothing is started.")
    parser.add_argument("--confirm-download",action="store_true");parser.add_argument("--stage",choices=["runtime","all"],default="all")
    o=parser.parse_args()
    if not o.confirm_download:parser.exit(2,"No changes. Pass --confirm-download to download into local_vision/.\n")
    run(o.stage)

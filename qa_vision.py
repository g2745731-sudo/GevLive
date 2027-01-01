"""End-to-end model probe with GENERATED graphics, never reads the desktop or moves the mouse."""
from __future__ import annotations
import argparse, json, os, shutil, struct, subprocess, threading, time, zlib
from pathlib import Path
import model_adapter

def png_rect(box, w=480, h=300):
    def chunk(t,data):
        return struct.pack(">I",len(data))+t+data+struct.pack(">I",zlib.crc32(t+data)&0xffffffff)
    pixels=bytearray()
    for y in range(h):
        pixels.append(0)
        for x in range(w):
            if box[0]<=x/w<=box[2] and box[1]<=y/h<=box[3]:
                rgb=(24,100,242)
            elif 10<=y<=28:rgb=(52,63,74)
            else:rgb=(237,240,244)
            pixels.extend(rgb)
    return model_adapter.PNG+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(pixels,1))+chunk(b"IEND",b"")

def usage(exe):
    if not exe:return None
    try:
        flags=getattr(subprocess,"CREATE_NO_WINDOW",0)
        raw=subprocess.run([exe,"--query-gpu=utilization.gpu,memory.used","--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=flags,timeout=2,
            check=True).stdout.decode(errors="replace").strip().splitlines()[0]
        vals=[int(i.strip()) for i in raw.split(",")]
        return vals
    except Exception:return None

def main():
    root=Path(__file__).resolve().parent;profile=root/"Qwen3-VL-local.json"
    if not profile.is_file():
        print("No profile; weights were not installed. Real inference NOT RUN.")
        return 2
    gpu=shutil.which("nvidia-smi.exe")
    if not gpu:
        p=Path(os.environ["SystemRoot"])/"System32"/"nvidia-smi.exe"
        if p.is_file():gpu=str(p)
    rec=[];samples=[];done=threading.Event()
    base=usage(gpu)
    def monitor():
        while not done.is_set():
            val=usage(gpu)
            if val:samples.append(val)
            done.wait(.35)
    th=threading.Thread(target=monitor,daemon=True);th.start()
    errs=[]
    try:
        for rect,question in [((.62,.55,.92,.83),"Point to the center of the blue rectangle."),
                ((.05,.17,.32,.40),"Покажи центр синего прямоугольника.")]:
            frame=png_rect(rect)
            start=time.perf_counter()
            try:
                suggestion=model_adapter.suggest("",question,frame,timeout=120,plugin=profile)
                x,y=suggestion.get("x",-1),suggestion.get("y",-1)
                good=(suggestion["action"]=="point" and rect[0]<=x<=rect[2] and rect[1]<=y<=rect[3])
                rec.append({"seconds":round(time.perf_counter()-start,2),"action":suggestion["action"],"xy":[x,y],"target_box":rect,"on_target":good})
                if not good:errs.append("incorrect point")
            except Exception as exc:
                rec.append({"seconds":round(time.perf_counter()-start,2),"error":str(exc)})
                errs.append(str(exc));break
            print(json.dumps(rec[-1],ensure_ascii=True),flush=True)
        if not errs:
            controls=[{"id":"c1","kind":"button","label":"Open","bbox":[.05,.2,.25,.4]},
                {"id":"c2","kind":"button","label":"Save","bbox":[.3,.2,.5,.4]},
                {"id":"c3","kind":"button","label":"Export","bbox":[.55,.2,.75,.4]}]
            start=time.perf_counter()
            try:
                pick=model_adapter.suggest_semantic("","Сохрани проект.",controls,timeout=90,plugin=profile)
                on=(pick["action"]=="point" and pick.get("id")=="c2")
                rec.append({"seconds":round(time.perf_counter()-start,2),"semantic_only":True,"id":pick.get("id"),"correct":on})
                if not on:errs.append("incorrect semantic ID")
            except Exception as exc:
                rec.append({"semantic_only":True,"error":str(exc)});errs.append(str(exc))
            print(json.dumps(rec[-1],ensure_ascii=True),flush=True)
    finally:
        model_adapter.stop_local_model();done.set();th.join(3)
    result={"test":"TWO_GENERATED_RECTANGLES_AND_TEXT_ONLY_UI_MAP","pass":len(rec)==3 and not errs,"cases":rec,
            "whole_gpu_baseline_util_pct_vram_MiB":base,"whole_gpu_peak_used_MiB":max((s[1] for s in samples),default=None),
            "whole_gpu_peak_util_pct":max((s[0] for s in samples),default=None)}
    print(json.dumps(result,ensure_ascii=True),flush=True)
    return 0 if result["pass"] else 1
if __name__=="__main__":raise SystemExit(main())

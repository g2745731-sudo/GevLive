"""Optional local visual-grounding test using a drawn 960x600 Russian interface; no real capture/input."""
from pathlib import Path
from io import BytesIO
import json,time
from PIL import Image,ImageDraw,ImageFont
import model_adapter as a
from runtime_paths import ROOT
im=Image.new("RGB",(960,600),(35,39,49));di=ImageDraw.Draw(im)
ff=ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",21)
title=ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",25)
di.rectangle([0,0,959,84],fill=(46,51,65));di.text((20,20),"Видеомонтаж  /  Проект",font=title,fill="white")
di.rounded_rectangle([24,110,640,472],12,fill=(22,25,32));di.text((242,273),"Предпросмотр",font=title,fill=(137,144,159))
di.rounded_rectangle([659,110,937,472],12,fill=(45,51,62));di.text((686,136),"Инструменты",font=title,fill="white")
buttons={"Открыть":(681,201,911,256),"Сохранить":(681,292,911,347),"Отмена":(42,510,243,570),"Экспорт":(699,510,915,570)}
for label,(l,t,r,b) in buttons.items():
 di.rounded_rectangle([l,t,r,b],9,fill=(64,89,127))
 di.text(((l+r)//2,(t+b)//2),label,anchor="mm",font=ff,fill=(247,248,251))
buff=BytesIO();im.save(buff,"PNG",compress_level=1);p=ROOT/"Qwen3-VL-local.json"
try:
 for name in ["Экспорт","Открыть"]:
  start=time.perf_counter();v=a.suggest("","Покажи кнопку «"+name+"».",buff.getvalue(),timeout=90,plugin=p)
  xy=None
  if v["action"]=="point":xy=(round(960*v["x"]),round(600*v["y"]))
  l,t,r,b=buttons[name];inside=bool(xy and l<=xy[0]<=r and t<=xy[1]<=b)
  print(json.dumps({"target":name,"size":[960,600],"t":round(time.perf_counter()-start,2),"xy":xy,"on_target":inside},ensure_ascii=True),flush=True)
finally:a.stop_local_model()

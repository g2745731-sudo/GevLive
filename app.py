"""GevLive • local visual copilot. Run this file with Python 3.10+ on Windows."""
from __future__ import annotations
import io
import json
import os
import sys
import queue
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageTk, ImageChops, ImageStat
import actions as act
from capture import CaptureStream
import model_adapter as ai
import install_status as kit
import uia_lookup
from runtime_paths import ROOT

BG='#12171d'; PANEL='#1b222b'; EDGE='#354253'; TXT='#eff3f5'; MUTED='#acbac4'; MINT='#98e7cb'; AMBER='#ffc783'
DEMO='Демо • без захвата'; WINDOW='Выбранное окно'

def compact(frame):
    buf=io.BytesIO();frame.to_pil().save(buf,format='PNG',compress_level=1);return buf.getvalue()

class GevLive:
    def __init__(self,root):
        self.root=root;root.title('GevLive • локальный визуальный помощник');root.geometry('1050x748');root.minsize(800,660);root.configure(bg=BG)
        self.stream=None;self.frame=None;self.target=None;self.targetmap={}; self.result_q=queue.Queue()
        self.gen=0;self.ticket=0; self.pending=False; self.prop=None;self.plan_im=None;self.plan_target=None;self.arm_key=None;self.arm_kind=None
        self.plugin=None; self._cli_ok=set(); self.infer_cancel=None;self.model_epoch=0;self.tk_img=None;self.seq=0;self.paintbox=None;self.last_scan=0.;self.last_install=0.;self.sample=None;self.next_infer=0.;self.started=0.;self.closing=False
        self.source=tk.StringVar(value=DEMO);self.targetname=tk.StringVar();self.model=tk.StringVar();self.cmd=tk.StringVar(value='Покажи, куда нажать дальше.')
        self.semantic=tk.BooleanVar(value=False);self.map_status=tk.StringVar(value='Карта UIA выключена.')
        self.mcp_enabled=tk.BooleanVar(value=False);self.mcp_status=tk.StringVar(value='MCP выключен.')
        self.mcp_bridge=None;self.mcp_published=False
        self.map_epoch=0;self.map_rev=0;self.map_pending=False;self.map_cancel=None;self.map_controls=[]
        self.map_frame=None;self.map_at=0.;self.next_map=0.;self.map_truncated=False;self.map_dirty=False;self.map_requested=False
        self.armed=tk.BooleanVar(value=False);self.observe=tk.BooleanVar(value=False);self.status=tk.StringVar(value='Остановлено. При запуске экран не захватывается.')
        self.advice=tk.StringVar(value='Начни с демо. Выбери точку прямо на превью или подключи локальную модель.')
        self.state=tk.StringVar(value='●  ОСТАНОВЛЕНО');self.perf=tk.StringVar(value='— fps');self.backend=tk.StringVar(value='Модель не выбрана.')
        self.install_text=tk.StringVar(value='Qwen: проверка локальных файлов…');self.install_pct=tk.DoubleVar(value=0.)
        self.build();self.poll_install();self.root.protocol('WM_DELETE_WINDOW',self.close);root.bind('<Escape>',lambda e:self.stop());self.job=root.after(25,self.tick)
    def lbl(self,parent,text=None,var=None,size=10,fg=TXT,bg=PANEL,bold=False,**kw):
        return tk.Label(parent,text=text,textvariable=var,bg=bg,fg=fg,font=('Segoe UI',size,'bold' if bold else 'normal'),anchor='w',justify='left',**kw)
    def btn(self,parent,text,cmd,accent=False):
        return tk.Button(parent,text=text,command=cmd,bg=MINT if accent else '#2d3946',fg='#112820' if accent else TXT,activebackground=('#b0f3db' if accent else EDGE),activeforeground=TXT,bd=0,highlightthickness=0,padx=10,pady=5,cursor='hand2',font=('Segoe UI',9,'bold'))
    def build(self):
        r=self.root; h=tk.Frame(r,bg=BG);h.pack(fill='x',padx=20,pady=(14,9))
        self.lbl(h,'GEV / LIVE',size=20,fg=MINT,bg=BG,bold=True).pack(side='left')
        self.lbl(h,'ВИЗУАЛЬНЫЙ ПОМОЩНИК',size=9,fg=MUTED,bg=BG,bold=True).pack(side='left',padx=14)
        self.lbl(h,var=self.state,size=9,fg=MINT,bg=BG,bold=True).pack(side='right')
        body=tk.Frame(r,bg=BG);body.pack(fill='both',expand=True,padx=16,pady=0)
        side=tk.Frame(body,bg=PANEL,width=290);side.pack(side='left',fill='y',padx=(0,10));side.pack_propagate(False)
        def lab(text):self.lbl(side,text,size=9,fg=MINT,bold=True).pack(fill='x',padx=12,pady=(10,2))
        def row():
            x=tk.Frame(side,bg=PANEL);x.pack(fill='x',padx=12,pady=2);return x
        lab('01   ИСТОЧНИК')
        sc=ttk.Combobox(side,state='readonly',textvariable=self.source,values=[DEMO,WINDOW]);sc.pack(fill='x',padx=12,pady=3);sc.bind('<<ComboboxSelected>>',self.set_source);self.source_ctl=sc
        self.target_ctl=ttk.Combobox(side,textvariable=self.targetname,state='disabled');self.target_ctl.pack(fill='x',padx=12,pady=2)
        x=row();self.btn(x,'Список окон',self.refresh_windows).pack(side='left');self.btn(x,'▶  Старт',self.start,True).pack(side='right')
        lab('02   ЛОКАЛЬНАЯ МОДЕЛЬ')
        self.model_ctl=ttk.Combobox(side,textvariable=self.model,state='readonly');self.model_ctl.pack(fill='x',padx=12,pady=2);self.model_ctl.bind('<<ComboboxSelected>>',self.model_changed)
        x=row();self.btn(x,'Найти Ollama',self.discover).pack(side='left');self.btn(x,'CLI-профиль…',self.choose_profile).pack(side='right')
        self.lbl(side,var=self.backend,size=9,fg=MUTED,wraplength=262).pack(fill='x',padx=12,pady=3)
        lab('03   ЗАДАЧА / ИМЯ КНОПКИ')
        ttk.Entry(side,textvariable=self.cmd).pack(fill='x',padx=12,pady=2)
        x=row();self.btn(x,'ИИ-подсказка',self.one_step,True).pack(side='left');self.btn(x,'Точное имя · UIA',self.find_control).pack(side='right')
        tk.Checkbutton(side,text='Следить за изменениями',variable=self.observe,command=self.switch_watch,bg=PANEL,fg=TXT,activebackground=PANEL,activeforeground=TXT,selectcolor=EDGE,anchor='w',font=('Segoe UI',9)).pack(fill='x',padx=9)
        lab('04   ДЕЙСТВИЕ')
        tk.Checkbutton(side,text='Разрешить ручное применение',variable=self.armed,command=self.permit,bg=PANEL,fg=TXT,activebackground=PANEL,activeforeground=TXT,selectcolor=EDGE,anchor='w',font=('Segoe UI',9)).pack(fill='x',padx=9)
        x=row();self.btn(x,'Навести',lambda:self.arm('move')).pack(side='left');self.btn(x,'Один клик',lambda:self.arm('click')).pack(side='right')
        self.lbl(side,'Действие: активируй выбранное окно и нажми F8. Esc — отмена. Автокликов нет.',size=9,fg=MUTED,wraplength=263).pack(fill='x',padx=12,pady=5)
        self.btn(side,'■  Стоп',self.stop).pack(side='bottom',fill='x',padx=12,pady=10)
        main=tk.Frame(body,bg=BG);main.pack(side='left',fill='both',expand=True)
        bar=tk.Frame(main,bg=PANEL);bar.pack(fill='x')
        self.lbl(bar,'LIVE VIEW',fg=MINT,size=9,bold=True).pack(side='left',padx=10,pady=5);self.lbl(bar,var=self.perf,fg=MUTED,size=9).pack(side='right',padx=10)
        tk.Checkbutton(bar,text='Карта UIA · текст',variable=self.semantic,command=self.switch_semantics,bg=PANEL,fg=TXT,activebackground=PANEL,activeforeground=TXT,selectcolor=EDGE,font=('Segoe UI',9)).pack(side='left')
        install=tk.Frame(main,bg=PANEL);install.pack(fill='x',pady=(1,1))
        self.lbl(install,var=self.install_text,fg=MUTED,size=9).pack(side='left',padx=10,pady=4)
        ttk.Progressbar(install,variable=self.install_pct,maximum=100,length=128,mode='determinate').pack(side='right',padx=10)
        self.canvas=tk.Canvas(main,bg='#090d12',bd=0,highlightthickness=1,highlightbackground=EDGE);self.canvas.pack(fill='both',expand=True);self.canvas.bind('<Button-1>',self.mark)
        self.canvas.bind('<Configure>',lambda e:self.redraw())
        note=tk.Frame(main,bg=PANEL);self.note_panel=note;note.pack(fill='x',pady=(8,0));self.lbl(note,'ПРЕДЛОЖЕНИЕ',fg=AMBER,size=9,bold=True).pack(fill='x',padx=10,pady=(6,0))
        self.lbl(note,var=self.advice,wraplength=480,height=3).pack(fill='x',padx=10,pady=(0,6))
        self.status_ctl=self.lbl(r,var=self.status,bg=BG,fg=MUTED,size=9,wraplength=950);self.status_ctl.pack(fill='x',padx=18,pady=8)
        self.map_panel=tk.Frame(main,bg=PANEL)
        mh=tk.Frame(self.map_panel,bg=PANEL);mh.pack(fill='x',padx=6,pady=3)
        self.lbl(mh,'UIA • ТЕКСТ',fg=MINT,size=9,bold=True).pack(side='left')
        self.btn(mh,'Обновить',self.refresh_map).pack(side='right',padx=2)
        self.btn(mh,'Копировать JSON',self.copy_map).pack(side='right',padx=2)
        self.lbl(self.map_panel,var=self.map_status,fg=MUTED,size=9).pack(fill='x',padx=6,pady=2)
        mc=tk.Frame(self.map_panel,bg=PANEL);mc.pack(fill='x',padx=6,pady=(0,2))
        tk.Checkbutton(mc,text='Разрешить локальным MCP-клиентам',variable=self.mcp_enabled,command=self.switch_mcp,bg=PANEL,fg=TXT,activebackground=PANEL,activeforeground=TXT,selectcolor=EDGE,font=('Segoe UI',9)).pack(side='left')
        self.lbl(mc,var=self.mcp_status,fg=MINT,size=9).pack(side='right')
        area=tk.Frame(self.map_panel,bg=PANEL);area.pack(fill='both',expand=True,padx=6,pady=(0,3))
        self.map_tree=ttk.Treeview(area,columns=('id','name','kind','bbox'),show='headings',height=4,selectmode='browse')
        for col,title,width in [('id','ID',43),('name','Название',130),('kind','Тип',82),('bbox','Область 0…1',140)]:
            self.map_tree.heading(col,text=title);self.map_tree.column(col,width=width,minwidth=30,stretch=col in ('name','bbox'))
        sb=ttk.Scrollbar(area,orient='vertical',command=self.map_tree.yview);self.map_tree.configure(yscrollcommand=sb.set)
        sb.pack(side='right',fill='y');self.map_tree.pack(side='left',fill='both',expand=True)
        self.map_tree.bind('<Double-1>',lambda e:self.pick_map());self.map_tree.bind('<Return>',lambda e:self.pick_map())
        self.btn(self.map_panel,'Выбрать строку → маркер',self.pick_map).pack(fill='x',padx=6,pady=(0,4))
    def set_source(self,e=None):
        self.stop(); self.target_ctl.configure(state='readonly' if self.source.get()==WINDOW else 'disabled')
        if self.source.get()==WINDOW:self.refresh_windows()
    def refresh_windows(self):
        if self.stream:self.status.set('Сначала останови текущий захват.');return
        if self.source.get()!=WINDOW:self.status.set('Для выбора окна переключи источник с демо на «Выбранное окно».');return
        try:
            self.targetmap={f'{t.title[:70]}  [{t.hwnd:X}]':t for t in act.windows()}
            vals=list(self.targetmap);self.target_ctl.configure(values=vals,state='readonly');self.targetname.set('')
            self.status.set('Выбери нужное окно в списке. Пока захват не начат.')
        except Exception as ex:self.status.set(str(ex))
    def start(self):
        if self.stream:return
        mode='demo' if self.source.get()==DEMO else 'window'; t=None; w,h=880,496
        if mode=='window':
            chosen=self.targetmap.get(self.targetname.get())
            if not chosen:self.status.set('Сначала выбери окно из списка.');return
            t=act.target_info(chosen.hwnd)
            if t!=chosen:self.status.set('Окно изменилось. Обнови список и выбери заново.');return
            if not messagebox.askokcancel('Локальный захват',f'Показывать в GevLive только содержимое окна:\n\n{t.title}\n\nПоток не записывается. Кликов и отправки в облако нет.',parent=self.root):return
            ow,oh=t.rect[2]-t.rect[0],t.rect[3]-t.rect[1];factor=min(1.,960/ow,650/oh);w=max(16,int(ow*factor)//2*2);h=max(16,int(oh*factor)//2*2)
        try:
            s=CaptureStream(width=w,height=h,fps=30,source=mode,hwnd=t.hwnd if t else None,draw_mouse=False);s.start()
            self.stream=s;self.target=t;self.started=time.monotonic();self.gen+=1;self.seq=0;self.state.set('●  ДЕМО' if mode=='demo' else '●  ЗАХВАТ ОКНА')
            self.source_ctl.configure(state='disabled');self.target_ctl.configure(state='disabled')
            self.status.set('Поток запускается. Ни один реальный ввод не разрешён.')
        except Exception as ex:self.status.set('Не удалось запустить захват: '+str(ex))
    def cancel_arm(self):
        if self.arm_key:self.arm_key.close()
        self.arm_key=None;self.arm_kind=None
    def clear_plan(self):
        self.cancel_arm();self.prop=None;self.plan_im=None;self.plan_target=None
    def bundled(self,plugin=None):
        path=Path(plugin) if plugin else (Path(self.plugin) if self.plugin else None)
        return path is not None and path.resolve()==(ROOT/'Qwen3-VL-local.json').resolve()
    def ready_text(self):
        m=self.model.get()
        if not m:return 'Модель не выбрана. Демо и ручной режим доступны.'
        if m.startswith('CLI: '):
            return ('Qwen3-VL: локальный профиль, без облака.' if self.bundled() else 'Локальный llama.cpp CLI. Кадр временно в PNG.')
        return 'Ollama: локальная модель для текста.' if self.semantic.get() else 'Ollama: локальная vision-модель.'
    def cancel_model(self):
        self.ticket+=1
        if self.infer_cancel:self.infer_cancel.set()
        self.infer_cancel=None;self.pending=False;self.observe.set(False);self.sample=None
        try:ai.stop_local_model()
        except Exception as ex:
            self.backend.set('Ошибка остановки локального процесса: '+str(ex)[:160]);return
        self.backend.set(self.ready_text())
    def model_changed(self,event=None):
        self.model_epoch+=1;self.cancel_model();self.clear_plan();self.armed.set(False)
        self.advice.set('Выбрана новая модель. Для анализа используй кнопку «ИИ-подсказка».')
        self.status.set('Модель переключена; предыдущий анализ отменён.')
        self.redraw()
    def stop(self,msg='Остановлено. Превью очищено, новые кадры и действия не принимаются.'):
        self.gen+=1;self.model_epoch+=1;self.stop_map();self.cancel_model();self.clear_plan();self.armed.set(False)
        old,self.stream=self.stream,None;self.frame=None;self.target=None;self.seq=0;self.tk_img=None;self.paintbox=None
        if old:
            try:old.stop()
            except Exception:pass
        self.perf.set('— fps');self.state.set('●  ОСТАНОВЛЕНО');self.status.set(msg);self.advice.set('Кадры не сохраняются. Для захвата снова нажми «Старт».')
        self.source_ctl.configure(state='readonly');self.target_ctl.configure(state='readonly' if self.source.get()==WINDOW else 'disabled'); self.redraw()
    def close(self):
        self.closing=True
        try:self.root.after_cancel(self.job)
        except Exception:pass
        self.stop();self.root.destroy()
    def discover(self):
        self.cancel_model();self.clear_plan();self.armed.set(False);self.model_epoch+=1;epoch=self.model_epoch
        self.backend.set('Проверяю локальную Ollama…')
        text_only=self.semantic.get()
        def worker():
            try:self.result_q.put(('models',epoch,list((ai.discover_semantic_models if text_only else ai.discover_models)(timeout=1.5))))
            except Exception as ex:self.result_q.put(('models_error',epoch,str(ex)))
        threading.Thread(target=worker,daemon=True).start()
    def poll_install(self):
        info=kit.inspect();done,total=info['downloaded'],info['total']
        percent=100*done/max(1,total);self.install_pct.set(percent)
        if info['ready']:
            self.install_text.set('Qwen: комплект установлен · 100%')
            # Only select a completed package, never start inference or capture automatically.
            if not self.model.get():self.detect_preset(verified=True)
        elif done>=total:
            self.install_text.set('Qwen: 100% файлов · ожидается проверенный профиль')
        else:
            self.install_text.set(f'Qwen: {percent:.0f}% · {done/1e6:.0f} / {total/1e6:.0f} МБ')
    def detect_preset(self,verified=False):
        import json
        path=ROOT/'Qwen3-VL-local.json'
        if not verified and not kit.inspect()['ready']:return False
        if not path.exists():return False
        try:
            obj=json.loads(path.read_text(encoding='utf-8-sig'))
            if obj.get('backend')!='llama-mtmd-cli':return False
            paths=[ai.resolve_profile_file(path,obj[k],suf) for k,suf in (('executable','.exe'),('weights','.gguf'),('projector','.gguf'))]
            if not all(p.is_file() for p in paths):return False
            self.plugin=str(path); label='CLI: Qwen3-VL • локально'
            self.model_ctl.configure(values=[label]);self.model.set(label);self.backend.set('Qwen3-VL найден. Не запущен; первая загрузка после согласия.');return True
        except (OSError,ValueError,TypeError,KeyError,ai.AdapterError):return False
    def choose_profile(self):
        path=filedialog.askopenfilename(title='Локальный JSON-профиль llama.cpp',filetypes=[('JSON-профиль','*.json')],parent=self.root)
        if path:
            local=str(Path(path).resolve());is_pack=self.bundled(local)
            if is_pack and not kit.inspect()['ready']:
                self.status.set('Штатный комплект Qwen ещё не проверен. Дождись завершения установки.');return
            info=('Штатная Qwen обрабатывает кадр локально в памяти и сохраняет веса загруженными до остановки.' if is_pack else 'Для стороннего CLI кадр временно записывается на диск и затем удаляется.')
            if not messagebox.askyesno('Локальная модель','Загружай только свой доверенный профиль. Его локальный процесс получит изображение окна. '+info+' Продолжить?',parent=self.root):return
            self.model_epoch+=1;self.cancel_model();self.clear_plan();self.armed.set(False)
            self.plugin=local;self._cli_ok.add(local);label='CLI: '+Path(path).name
            self.model_ctl.configure(values=[label]);self.model.set(label);self.backend.set(self.ready_text());self.redraw()
    def switch_watch(self):
        if self.observe.get() and (not self.stream or not self.model.get()):
            self.observe.set(False);self.status.set('Сначала запусти поток и выбери локальную vision-модель.');return
        if not self.observe.get():
            self.cancel_model();self.status.set('Наблюдение выключено. Штатная локальная модель остановлена.')
        else:self.sample=None;self.map_dirty=True;self.next_infer=0.;self.status.set('По изменениям даются только подсказки, без автокликов.')
    def one_step(self):
        if self.semantic.get():self.semantic_step();return
        if not self.frame or not self.stream:self.status.set('Нужен запущенный видеопоток.');return
        if self.pending:self.status.set('Предыдущий запрос ещё обрабатывается.');return
        model=self.model.get();task=self.cmd.get().strip()
        if not model or not task:self.status.set('Нужны локальная vision-модель и описание задачи. Для ручной точки нажми в превью.');return
        plugin=self.plugin if model.startswith('CLI: ') else None
        if plugin and plugin not in self._cli_ok:
            detail=('Штатная Qwen обрабатывает изображение в памяти только на этом ПК; веса остаются загруженными до остановки.' if self.bundled(plugin) else 'CLI временно создаёт PNG и удаляет его после ответа.')
            if not messagebox.askyesno('Только на этом ПК','Передать кадр выбранного источника локальной модели? В облако он не отправляется. '+detail,parent=self.root):
                self.observe.set(False);return
            self._cli_ok.add(plugin)
        self.clear_plan();self.pending=True;self.ticket+=1;gen,ticket=self.gen,self.ticket
        event=threading.Event();self.infer_cancel=event
        snap=self.frame;target=self.target;self.status.set('Анализ локальной моделью. Захват продолжает работать.');self.advice.set('Модель ищет следующий шаг…')
        self.backend.set('Локальный анализ. При первом запросе загружаются веса.')
        def worker():
            try:
                if event.is_set():return
                png=compact(snap)
                if event.is_set():return
                out=ai.suggest(model,task,png,timeout=90,plugin=plugin,cancel_event=event)
                if not event.is_set():self.result_q.put(('suggest',gen,ticket,out,snap,target))
            except Exception as ex:
                if not event.is_set():self.result_q.put(('error',gen,ticket,str(ex)))
        threading.Thread(target=worker,daemon=True).start()
    def switch_mcp(self):
        if not self.mcp_enabled.get():self.disable_mcp();return
        if not self.semantic.get() or not self.stream or not self.target:
            self.mcp_enabled.set(False);self.status.set('MCP: нужна активная карта выбранного окна.');return
        if not messagebox.askyesno('Разрешить локальный MCP','Локальный подключённый клиент сможет читать общие названия и координаты кнопок из этой карты и предлагать их ID. Если клиент использует облачную модель, эти безопасные метки могут быть отправлены в её облако. Изображения, содержимое полей и документов не передаются. Ни мышью, ни клавиатурой клиент не управляет; для действия нужны твой выбор и F8. Разрешить до остановки карты?',parent=self.root):
            self.mcp_enabled.set(False);return
        try:
            from mcp_bridge import GuiBridge
            bridge=GuiBridge();self.mcp_bridge=bridge;bridge.enable();self.mcp_published=False
            self.mcp_status.set('MCP · включён');self.publish_mcp()
            self.status.set('Локальный MCP-сеанс включён. При остановке/смене окна доступ исчезает.')
        except Exception:self.disable_mcp();self.status.set('Не удалось открыть локальный MCP-сеанс.')
    def disable_mcp(self):
        old,self.mcp_bridge=self.mcp_bridge,None;self.mcp_enabled.set(False);self.mcp_published=False
        if old:
            try:old.disable()
            except Exception:pass
        self.mcp_status.set('MCP выключен.')
    def publish_mcp(self):
        if not self.mcp_bridge:return
        try:
            if self.semantic.get() and self.target and self.stream and self.map_controls and time.monotonic()-self.map_at<=5:
                self.mcp_bridge.publish(self.map_controls,self.map_rev);self.mcp_published=True
            elif self.mcp_published:
                self.mcp_bridge.clear();self.mcp_published=False
        except Exception:self.disable_mcp();self.status.set('MCP-сеанс остановлен из-за ошибки.')
    def check_mcp(self):
        if not self.mcp_bridge:return
        try:
            if time.monotonic()-self.map_at>5 or not self.map_controls:
                if self.mcp_published:self.mcp_bridge.clear();self.mcp_published=False
                return
            proposed=self.mcp_bridge.take_proposal()
            if proposed is None:return
            cid,rev=proposed
            if not self.semantic.get() or not self.target or not self.stream or rev!=self.map_rev or self.arm_key:return
            c=next((c for c in self.map_controls if c['id']==cid),None)
            if not c or not self.map_frame or act.target_info(self.target.hwnd)!=self.target:return
            self.cancel_model();self.clear_plan();self.armed.set(False)
            self.prop=self.map_point(c,rev,'Локальный MCP-клиент предложил команду. Это только маркер.')
            self.plan_im=self.map_frame.to_pil();self.plan_target=self.target
            self.advice.set('MCP предложил: '+c['label']+'. Проверь маркер, затем отдельно разреши действие и нажми F8.')
            self.status.set('Предложение MCP; ни одного автоматического клика.');self.redraw()
        except Exception:self.disable_mcp();self.status.set('MCP-сеанс остановлен из-за ошибки.')
    def stop_map(self):
        self.disable_mcp()
        self.map_epoch+=1;self.semantic.set(False);self.map_pending=False
        if self.map_cancel:self.map_cancel.set()
        self.map_cancel=None;self.map_controls=[];self.map_frame=None;self.map_at=0.
        self.map_truncated=False;self.map_requested=False;self.map_dirty=False
        self.map_rev+=1;self.map_status.set('Карта UIA выключена.')
        if hasattr(self,'map_tree'):
            self.map_tree.delete(*self.map_tree.get_children());self.map_panel.pack_forget()
    def switch_semantics(self):
        if not self.semantic.get():
            self.model_epoch+=1;self.stop_map();self.cancel_model();self.clear_plan();self.armed.set(False)
            self.status.set('Карта выключена. Изображение нейросети автоматически не передаётся.');self.redraw();return
        if not self.target or not self.stream:
            self.semantic.set(False);self.status.set('Для карты UIA сначала запусти захват выбранного окна.');return
        if not messagebox.askokcancel('Локальная карта UIA','Каждые 2,5 с читать только доступные общие названия кнопок и меню в выбранном окне? Не читаем содержимое документов, поля ввода или пароли. Для ИИ в этом режиме передаётся текст карты, не изображение. Действия только после отдельного F8.',parent=self.root):
            self.semantic.set(False);return
        self.model_epoch+=1;self.cancel_model();self.clear_plan();self.armed.set(False);self.map_epoch+=1;self.map_panel.pack(fill='x',pady=(8,0),before=self.note_panel)
        self.map_status.set('Карта включена. Получаю доступные команды…');self.status.set('Семантический режим: ИИ получает только текст карты.')
        self.refresh_map()
    def refresh_map(self):
        if not self.semantic.get() or not self.target or not self.stream:return
        if self.map_pending:return
        self.map_pending=True;epoch,gen=self.map_epoch,self.gen
        evt=threading.Event();self.map_cancel=evt;self.next_map=time.monotonic()+2.5
        target,stream=self.target,self.stream
        self.map_status.set('Обновляю карту UIA…')
        def worker():
            try:
                if evt.is_set():return
                if act.target_info(target.hwnd)!=target:raise ValueError('Окно изменилось.')
                result=uia_lookup.scan(target.hwnd,target.pid,target.rect,cancel_event=evt)
                if evt.is_set():return
                if act.target_info(target.hwnd)!=target:raise ValueError('Окно изменилось.')
                snap=stream.latest()
                if not evt.is_set():self.result_q.put(('map',gen,epoch,result,snap))
            except Exception as ex:
                if not evt.is_set():self.result_q.put(('map_error',gen,epoch,str(ex)))
        threading.Thread(target=worker,daemon=True).start()
    def accept_map(self,data,snap):
        controls=data.get('controls',[]);truncated=data.get('truncated',False)
        changed=controls!=self.map_controls or truncated!=self.map_truncated
        self.map_controls=controls;self.map_truncated=truncated;self.map_frame=snap;self.map_at=time.monotonic()
        if changed:
            self.map_rev+=1;self.map_dirty=True
            if self.prop and '_map_revision' in self.prop:
                self.clear_plan();self.armed.set(False);self.advice.set('Карта изменилась. Выбери элемент заново.');self.redraw()
            self.map_tree.delete(*self.map_tree.get_children())
            for c in controls:
                try:self.map_tree.insert('','end',iid=c['id'],values=(c['id'],c['label'],c['kind'],' '.join(f'{v:.2f}' for v in c['bbox'])))
                except (KeyError,tk.TclError):continue
        if controls:
            self.map_status.set(f'{len(controls)} доступных команд · 2,5 с'+(' · ограниченный список' if truncated else ''))
        else:self.map_status.set('Нет доступных известных кнопок. Можно выключить карту и использовать ИИ-картинку.')
        self.publish_mcp()
        if self.map_requested:
            self.map_requested=False;self.semantic_step()
    def copy_map(self):
        if not self.semantic.get() or not self.map_controls:
            self.status.set('Нет активной карты для копирования.');return
        self.root.clipboard_clear();self.root.clipboard_append(json.dumps({'controls':self.map_controls,'truncated':self.map_truncated},ensure_ascii=False,separators=(',',':')))
        self.status.set('Карта общих команд и координат скопирована; содержимое окна не копируется.')
    def map_point(self,c,revision,note):
        l,t,r,b=c['bbox']
        return {'action':'point','x':(l+r)/2,'y':(t+b)/2,'note':note,'_map_revision':revision}
    def pick_map(self):
        if not self.semantic.get() or not self.target or not self.stream:return
        sel=self.map_tree.selection();c=next((c for c in self.map_controls if sel and c['id']==sel[0]),None)
        if not c:self.status.set('Выбери строку карты.');return
        if not self.map_frame or time.monotonic()-self.map_at>5 or act.target_info(self.target.hwnd)!=self.target:
            self.status.set('Карта устарела; обнови и выбери снова.');self.refresh_map();return
        self.cancel_model();self.clear_plan();self.armed.set(False)
        self.prop=self.map_point(c,self.map_rev,'Команда выбрана из текстовой карты.')
        self.plan_im=self.map_frame.to_pil();self.plan_target=self.target
        self.advice.set('Выбран элемент '+c['label']+'. Проверь маркер перед подтверждением.');self.redraw()
    def semantic_step(self):
        if not self.semantic.get() or not self.stream or not self.target:
            self.status.set('Нужна активная карта выбранного окна.');return
        if self.pending:self.status.set('Предыдущий запрос ещё обрабатывается.');return
        if not self.map_at or time.monotonic()-self.map_at>4:
            self.map_requested=True;self.refresh_map();self.status.set('Обновляю карту для текстового запроса.');return
        if not self.map_controls:
            self.status.set('В карте нет известных команд. Отключи текстовый режим для анализа изображения.');return
        if not self.map_frame:
            self.status.set('Нет свежего превью для безопасной подсказки. Обнови карту.');return
        model=self.model.get();task=self.cmd.get().strip()
        if not model or not task:self.status.set('Выбери модель и введи задачу. Без ИИ можно выбрать любую строку карты.');return
        plugin=self.plugin if model.startswith('CLI: ') else None
        consent=('text',plugin or model)
        if consent not in self._cli_ok:
            if not messagebox.askyesno('Только текст UIA','Передать локальной модели только общие названия команд, ID, их тип и координаты? Изображение окна не передаётся.',parent=self.root):
                self.observe.set(False);return
            self._cli_ok.add(consent)
        self.clear_plan();self.pending=True;self.ticket+=1;gen,ticket=self.gen,self.ticket
        event=threading.Event();self.infer_cancel=event
        controls=[dict(c,bbox=list(c['bbox'])) for c in self.map_controls];rev=self.map_rev
        snap,target=self.map_frame,self.target
        self.backend.set('Текстовый запрос по карте, без изображения.');self.advice.set('Модель выбирает ID команды из карты…')
        self.status.set('Семантическая подсказка. Никаких кликов.')
        def worker():
            try:
                if event.is_set():return
                p=ai.suggest_semantic(model,task,controls,timeout=90,plugin=plugin,cancel_event=event)
                if event.is_set():return
                if not isinstance(p,dict):raise ValueError('Некорректный ответ текстовой модели.')
                if p.get('action')=='point':
                    c=next((c for c in controls if c['id']==p.get('id')),None)
                    if c is None:raise ValueError('Модель выбрала ID вне карты.')
                    p=self.map_point(c,rev,p.get('note') or 'Текстовая модель выбрала команду карты.')
                self.result_q.put(('semantic_suggest',gen,ticket,p,snap,target,rev))
            except Exception as ex:
                if not event.is_set():self.result_q.put(('semantic_error',gen,ticket,str(ex)))
        threading.Thread(target=worker,daemon=True).start()
    def find_control(self):
        if not self.stream or not self.target or not self.frame:
            self.status.set('UIA: запусти захват выбранного реального окна. В демо поиск отключён.');return
        name=self.cmd.get().strip()
        if not name or len(name)>160:
            self.status.set('Введи точное видимое имя кнопки (например, «Экспорт»), без задания обычным языком.');return
        self.cancel_model();self.clear_plan();self.armed.set(False);self.pending=True
        gen,ticket=self.gen,self.ticket;event=threading.Event();self.infer_cancel=event
        target,stream=self.target,self.stream
        self.advice.set('Ищу единственную доступную кнопку с точным именем только в выбранном окне…')
        self.status.set('Поиск Windows UI Automation (без ИИ). Ввод отключён.')
        def worker():
            try:
                if event.is_set():return
                if act.target_info(target.hwnd)!=target:raise ValueError('Окно изменилось; выбери заново.')
                result=uia_lookup.lookup(target.hwnd,target.pid,name,target.rect,cancel_event=event)
                if event.is_set():return
                if act.target_info(target.hwnd)!=target:raise ValueError('Окно изменилось; выбери заново.')
                snap=stream.latest()
                if not snap or time.monotonic()-snap.timestamp>.8:raise ValueError('Нет свежего кадра выбранного окна. Повтори поиск.')
                if not event.is_set():self.result_q.put(('uia',gen,ticket,result,snap,target))
            except Exception as ex:
                if not event.is_set():self.result_q.put(('uia_error',gen,ticket,str(ex)))
        threading.Thread(target=worker,daemon=True).start()
    def permit(self):
        if self.armed.get():
            if not self.stream or not self.target:self.armed.set(False);self.status.set('В демо системный курсор и клики отключены. Выбери реальное окно.');return
            self.status.set('Ручное применение включено. Для каждого действия нужны выбор и подтверждение F8.')
        else:self.cancel_arm();self.status.set('Системный ввод выключен.')
    def mark(self,e):
        if not self.frame or not self.paintbox:return
        l,t,w,h=self.paintbox
        if not(l<=e.x<l+w and t<=e.y<t+h):return
        if self.pending or self.observe.get():self.cancel_model()
        self.clear_plan()
        self.prop={'action':'point','x':(e.x-l)/max(w-1,1),'y':(e.y-t)/max(h-1,1),'note':'Точка выбрана вручную.'}
        self.plan_im=self.frame.to_pil();self.plan_target=self.target
        self.advice.set('Точка выбрана на превью. '+('Демо: реального ввода нет.' if not self.target else 'Проверь маркер; выбери «Навести» или «Один клик».'));self.redraw()
    def arm(self,kind):
        if not self.armed.get() or not self.target or not self.stream or not self.prop or self.prop.get('action')!='point':
            self.status.set('Нужно выбрать окно, включить ручное применение и отметить точку.');return
        if self.arm_key:self.status.set('Уже ожидается подтверждение; Esc отменяет.');return
        self.observe.set(False);self.arm_key=act.ConfirmKey();self.arm_kind=kind;self.arm_until=time.monotonic()+20
        self.advice.set(('ТОЛЬКО НАВЕДЕНИЕ' if kind=='move' else 'ОДИН ЛЕВЫЙ КЛИК')+' → переключись в выбранное окно и нажми F8. Не подтверждай удаление, отправку или оплату без проверки. Esc отменяет.')
    def confirm(self):
        kind=self.arm_kind;self.cancel_arm()
        try:
            if not self.armed.get() or not self.target or not self.stream:raise ValueError('Управление уже выключено.')
            snap=self.stream.latest(); p=self.prop; target=self.plan_target
            if not snap or not p or not target or self.plan_im is None:raise ValueError('Нет активного кадра или предложения.')
            now=act.target_info(target.hwnd); x,y=p['x'],p['y'];px,py=act.point_px(x,y,target.rect)
            act.validate_point(p,target,now,act.foreground(),act.top_at(px,py),time.monotonic()-snap.timestamp)
            if not act.frame_matches(self.plan_im,snap.to_pil(),x,y):raise ValueError('Изображение изменилось в зоне действия. Отметь точку заново.')
            act.execute_point(target,x,y,kind);self.status.set('Применено одно действие. Автоматического продолжения нет.')
        except Exception as ex:self.status.set('Не выполнено: '+str(ex))
        self.clear_plan();self.armed.set(False);self.advice.set('Для следующего действия снова выбери и проверь точку.');self.redraw()
    def redraw(self):
        if not hasattr(self,'canvas'):return
        c=self.canvas;cw,ch=max(2,c.winfo_width()),max(2,c.winfo_height());c.delete('all')
        if self.frame is None:
            c.create_text(cw/2,ch/2,text='G  /  L\n\nПоток выключен',fill='#7e8d98',justify='center',font=('Segoe UI',14));self.paintbox=None;return
        im=self.frame.to_pil();s=min(cw/im.width,ch/im.height);w=max(1,round(im.width*s));h=max(1,round(im.height*s));l=(cw-w)//2;t=(ch-h)//2;self.paintbox=(l,t,w,h)
        self.tk_img=ImageTk.PhotoImage(im.resize((w,h),Image.Resampling.BILINEAR));c.create_image(l,t,image=self.tk_img,anchor='nw')
        p=self.prop
        if p and p.get('action')=='point':
            x=l+p['x']*(w-1);y=t+p['y']*(h-1)
            for color,wd in (('black',4),(MINT,2)):
                c.create_oval(x-10,y-10,x+10,y+10,outline=color,width=wd);c.create_line(x-16,y,x+16,y,fill=color,width=wd);c.create_line(x,y-16,x,y+16,fill=color,width=wd)
    def messages(self):
        while True:
            try:v=self.result_q.get_nowait()
            except queue.Empty:return
            if v[0] in ('map','map_error'):
                if not self.semantic.get() or v[1]!=self.gen or v[2]!=self.map_epoch:continue
                self.map_pending=False;self.map_cancel=None
                if v[0]=='map_error':
                    self.accept_map({'controls':[],'truncated':False},None)
                    self.map_status.set('UIA недоступна; обнови или выключи карту для vision.')
                else:self.accept_map(v[3],v[4])
                continue
            if v[0]=='models':
                if v[1]!=self.model_epoch:continue
                vals=v[2];self.model_ctl.configure(values=vals);self.plugin=None;self.model.set(vals[0] if vals else '')
                label='текстовых' if self.semantic.get() else 'vision';self.backend.set(f'Найдено локальных {label}-моделей: {len(vals)}.' if vals else 'Подходящих локальных моделей Ollama не найдено. Ручная карта и демо доступны.');
                if not vals:self.detect_preset()
                continue
            if v[0]=='models_error':
                if v[1]==self.model_epoch:self.backend.set(v[2][:200])
                continue
            if v[1]!=self.gen or v[2]!=self.ticket:continue
            self.pending=False;self.infer_cancel=None
            if v[0] in ('error','uia_error','semantic_error'):
                self.cancel_model();self.advice.set(str(v[3])[:240]);self.status.set('Поиск остановлен. Управление не выполнялось.' if v[0]=='uia_error' else 'Локальный анализ остановлен. Управление не выполнялось.');continue
            if v[0]=='semantic_suggest' and (not self.semantic.get() or v[6]!=self.map_rev):
                self.advice.set('Карта изменилась. Старый ответ проигнорирован.');self.map_dirty=True;continue
            _,_,_,p,snap,target,*_=v
            if not isinstance(p,dict) or p.get('action') not in ('point','wait','done'):self.cancel_model();self.advice.set('Неизвестное предложение пропущено.');continue
            if p['action']=='point':
                try:act.point_px(p.get('x'),p.get('y'),(0,0,100,100))
                except Exception:self.cancel_model();self.advice.set('Недопустимые координаты, действие заблокировано.');continue
            self.clear_plan();self.prop=p;self.plan_im=snap.to_pil();self.plan_target=target
            self.backend.set('Текстовая подсказка получена без изображения.' if v[0]=='semantic_suggest' else ('Qwen: ответ получен. Веса остаются загружены до остановки.' if v[0]=='suggest' and self.model.get().startswith('CLI: ') and self.bundled() else self.ready_text()))
            self.advice.set(str(p.get('note') or p['action'])[:300]);self.status.set('Точное имя найдено UIA; проверь маркер. Для наведения/одного клика требуется F8.' if v[0]=='uia' else 'Результат модели — только подсказка. Для применения вручную проверь маркер.');self.redraw()
    def tick(self):
        if self.closing:return
        try:
            self.messages(); now=time.monotonic()
            if now-self.last_install>=2:
                self.last_install=now;self.poll_install()
            if self.stream:
                state=self.stream.status(); fr=self.stream.latest()
                if state['state']=='error' or (not fr and now-self.started>12):
                    self.stop('Поток остановлен: '+(state.get('error') or 'источник не дал кадр')[-260:])
                elif fr:
                    if self.target and now-self.last_scan>.35:
                        self.last_scan=now
                        if act.target_info(self.target.hwnd)!=self.target:
                            self.stop('Окно изменилось, перемещено, свёрнуто или закрыто. Для нового выбора обнови список.');return
                    if fr.seq!=self.seq:
                        self.frame=fr;self.seq=fr.seq;self.redraw();self.perf.set(f'{state["fps"]:.0f} fps   ·   {fr.width}×{fr.height}')
                    if self.semantic.get():
                        if now>=self.next_map and not self.map_pending:self.refresh_map()
                        if self.observe.get() and self.map_dirty and self.map_controls and not self.pending and not self.arm_key and now>=self.next_infer:
                            self.map_dirty=False;self.next_infer=now+4.;self.semantic_step()
                    elif self.observe.get() and not self.pending and not self.arm_key and now>=self.next_infer:
                        self.next_infer=now+4.;tiny=fr.to_pil().convert('L').resize((32,24))
                        if self.sample is None or ImageStat.Stat(ImageChops.difference(tiny,self.sample)).mean[0]>2.5:
                            self.sample=tiny;self.one_step()
            self.check_mcp()
            if self.arm_key:
                try:event=self.arm_key.events.get_nowait()
                except queue.Empty:event=''
                if event=='confirm':self.confirm()
                elif event=='stop':self.stop('Действие отменено. Захват остановлен.')
                elif event=='unavailable' or now>self.arm_until:
                    self.cancel_arm();self.armed.set(False);self.status.set('Подтверждение недоступно или истекло. Ввод не выполнен.')
        except Exception as ex:self.stop('Безопасная остановка: '+str(ex))
        finally:
            if not self.closing:self.job=self.root.after(35,self.tick)

if __name__=='__main__':
    if '--self-test' in sys.argv:
        import qa_selftest
        raise SystemExit(qa_selftest.run())
    act.dpi_aware();root=tk.Tk();app=GevLive(root);root.mainloop()

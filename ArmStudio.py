"""Right-arm editor with offline preview and a bounded live playback session."""
from copy import deepcopy
from pathlib import Path
from queue import Empty
import math
import subprocess
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np

import ArmMotion as motion
import StudioClip as sc


ROOT = Path(__file__).resolve().parent
ACTIONS = ROOT/"actions"
INK,MUTED,EDGE,BG,PAPER = "#172e42","#607489","#d2dee9","#eff4f8","#ffffff"
BLUE,TEAL,AMBER,RED = "#2759c5","#008266","#b96b12","#bd3b29"
FONT = "Microsoft YaHei UI"
LIVE_HINT = "修改后请另存。点击实机播放后，20 秒内切回游戏。小键盘 0 可提前收手。"
FEEDBACK = (OSError,ValueError,IndexError,KeyError,ArithmeticError,subprocess.SubprocessError)
SHOULDER = ((.22,.92),(-.55,.75),(.10,.75))
SPACES = {"shoulder":"肩部目标 · 臂长比例   /   实机需 0.0.16 及以上", "body":"身体坐标 · 腕部偏移", "world":"世界坐标 · 腕部偏移"}
TITLES = {"hello":"抬手挥手","hello-light":"轻抬手","hello-half":"半幅挥手","high-wave":"高举挥手",
          "landmark-wave":"人体轨迹挥手","tracked-wave":"实机跟随回放","raise":"举手停留",
          "swing":"前后摆动","wave":"左右摆动","sweep":"摆腕",
          "reach":"伸手","slide":"横移","arc":"弧线"}


def sample_all(obj):
    keys = [(k["frame"],np.array(k["offset"]),k["gain"]) for k in obj["keys"]]
    return [(p,float(g)) for p,g in (motion.sample(keys,t) for t in range(72))]


def warning(space,track):
    absolute = space=="shoulder"
    low,high,step = (.37999,.95501,.05501) if absolute else (.00299,.03001,.00601)
    previous,gain = track[0]
    for i,(pos,g) in enumerate(track):
        if absolute:
            for axis,value,(lo,hi) in zip("XYZ",pos,SHOULDER):
                if not lo-.00001<=value<=hi+.00001:
                    return f"第 {i} 帧的 {axis} 超界，请调至 {lo} 至 {hi}。"
        if not low-1e-8<=np.linalg.norm(pos)<=high+1e-8:
            return f"第 {i} 帧超出目标半径范围，请调整到 {low:g} 至 {high:g}。"
        if np.linalg.norm(pos-previous)>step+1e-8:
            return f"第 {i} 帧移动过快，请拉开关键帧间距或减小位移。"
        if not .199999<=g<=1.000001 or abs(g-gain)>.1001:
            return f"第 {i} 帧增益变化过快，请调整相邻关键帧的增益。"
        previous,gain = pos,g
    return ""


def command(path,repeat=1,cue=False):
    def quote(p):
        return "'"+str(p.resolve()).replace("'","''")+"'"
    flags = sc.play_args(path,repeat,cue)[2:]
    return " ".join([f"python {quote(ROOT/'ArmSession.py')} --once {quote(path)}",*flags])


def label(parent,text="",size=10,fg=INK,bold=False,**kw):
    return tk.Label(parent,text=text,fg=fg,bg=parent["background"],
                    font=(FONT,size,"bold" if bold else "normal"),**kw)


def button(parent,text,fn,accent=False):
    return tk.Button(parent,text=text,command=fn,bg=BLUE if accent else "#e6edf5",
                     fg=PAPER if accent else INK,activebackground="#d5e4fb",activeforeground=INK,
                     disabledforeground="#94a6ba",relief="flat",bd=0,font=(FONT,10),
                     padx=10,pady=5,cursor="hand2")


def panel(parent):
    return tk.Frame(parent,bg=PAPER,highlightbackground=EDGE,highlightthickness=1)


def dot(c,x,y,r,color,outline=PAPER):
    c.create_oval(x-r,y-r,x+r,y+r,fill=color,outline=outline,width=1.5)


class Studio:
    def __init__(self,root):
        self.root = root
        root.title("ActionMod   /   右臂动作编辑器")
        root.configure(bg=BG)
        root.geometry(f"{min(root.winfo_screenwidth()-20,1230)}x{min(root.winfo_screenheight()-85,800)}")
        root.minsize(940,620)
        self.c = self.points = self.summary = self.timer = self.loop = None
        self.history,self.plots = [],[]
        self.frame = self.view = 0
        self.drag = None
        self.obj = self.path = None
        self.session = None
        self.valid = self.dirty = self.draft = False
        self.build()
        presets = self.presets()
        for candidate in (ACTIONS/"hello.json",ACTIONS/"wave.json",*presets):
            if candidate.is_file(): self.open(candidate)
            if self.obj is not None: break
        if self.obj is None:
            messagebox.showerror("动作编辑器","请检查 actions 文件夹中的预设。",parent=root)
            root.after_idle(root.destroy)
            return
        root.after(60,self.reference)
        root.bind("<space>",self.shortcut)
        root.bind("<Left>",self.shortcut)
        root.bind("<Right>",self.shortcut)
        root.bind("<Control-z>",lambda e:self.undo())
        root.bind("<Control-Shift-S>",lambda e:self.save())
        root.protocol("WM_DELETE_WINDOW",self.close)

    def build(self):
        bar = tk.Frame(self.root,bg=PAPER,padx=12,pady=9)
        bar.pack(fill="x")
        label(bar,"右臂动作编辑器",14,bold=True).pack(side="left",padx=(0,7))
        self.once = button(bar,"实机播放一次",self.live,True)
        self.once.configure(bg=TEAL,state="disabled")
        self.once.pack(side="right",padx=(6,0))
        self.copier = button(bar,"复制命令",self.copy)
        self.copier.pack(side="right")
        self.chooser = ttk.Combobox(bar,state="readonly",width=20,font=(FONT,10))
        self.chooser.pack(side="left",padx=4)
        self.chooser.bind("<<ComboboxSelected>>",self.choose)
        button(bar,"打开动作",self.open).pack(side="left",padx=3)
        button(bar,"参考日志",lambda:self.reference(True)).pack(side="left",padx=3)
        self.saver = button(bar,"另存为",self.save,True)
        self.saver.pack(side="left",padx=3)
        livebar = tk.Frame(self.root,bg=BG)
        livebar.pack(fill="x",padx=14,pady=(7,0))
        self.count = ttk.Combobox(livebar,state="readonly",values=[f"{n} 遍" for n in range(1,7)],width=6,font=(FONT,10))
        self.count.current(0)
        self.count.bind("<<ComboboxSelected>>",lambda e:self.caption())
        self.count.pack(side="right")
        self.cue = ttk.Combobox(livebar,state="readonly",values=("准备后即播","按 F6 开始"),width=12,font=(FONT,10))
        self.cue.current(0)
        self.cue.bind("<<ComboboxSelected>>",lambda e:self.caption())
        self.cue.pack(side="right",padx=6)
        label(livebar,"实机",9,MUTED).pack(side="right")
        self.live_info = label(livebar,LIVE_HINT,9,MUTED,
                               anchor="w",justify="left",wraplength=650)
        self.live_info.pack(side="left",fill="x",expand=True)
        self.status = label(self.root,"正在读取本地参考动作…",10,MUTED,anchor="w",justify="left",wraplength=910)
        self.status.pack(side="bottom",fill="x",padx=16,pady=(5,0))

        section = panel(self.root)
        section.pack(side="bottom",fill="x",padx=12,pady=(8,0))
        row = tk.Frame(section,bg=PAPER)
        row.pack(fill="x",padx=12,pady=(8,0))
        self.playbtn = button(row,"预演",self.play,True)
        self.playbtn.pack(side="left")
        self.rate = ttk.Combobox(row,state="readonly",values=("0.25×","0.5×","1×"),width=6)
        self.rate.current(1)
        self.rate.pack(side="left",padx=6)
        self.frame_text = label(row,"",11,BLUE,True,width=10)
        self.frame_text.pack(side="left")
        for text,fn in (("上一键",lambda:self.step_key(-1)),("下一键",lambda:self.step_key(1)),
                        ("加关键帧",self.add),("删除键",self.remove),("撤销",self.undo)):
            button(row,text,fn).pack(side="left",padx=3)
        self.nkeys = label(row,"",9,MUTED)
        self.nkeys.pack(side="right")
        self.timeline = tk.Canvas(section,bg=PAPER,height=86,highlightthickness=0,cursor="hand2")
        self.timeline.pack(fill="x",padx=12,pady=(3,4))
        self.timeline.bind("<Configure>",lambda e:self.timeline_draw())
        self.timeline.bind("<Button-1>",self.time_start)
        self.timeline.bind("<B1-Motion>",self.time_drag)
        self.timeline.bind("<ButtonRelease-1>",self.finish_drag)

        controls = tk.Frame(section,bg="#f8fbfd",padx=12,pady=9)
        controls.pack(fill="x")
        self.fields = []
        for name in "XYZ":
            label(controls,name,10,MUTED,True).pack(side="left",padx=(3,4))
            field = ttk.Entry(controls,font=("Consolas",11),width=10,justify="right")
            field.pack(side="left",padx=(0,7))
            field.bind("<Return>",self.set_values)
            field.bind("<Escape>",lambda e:self.update_frame())
            field.bind("<KeyRelease>",self.pending)
            self.fields.append(field)
        button(controls,"应用坐标",self.set_values).pack(side="left",padx=3)
        label(controls,"增益",10,MUTED).pack(side="left",padx=(18,4))
        self.gain = tk.DoubleVar(value=1.)
        self.gain_slider = ttk.Scale(controls,from_=.2,to=1.,variable=self.gain,command=self.change_gain)
        self.gain_slider.pack(side="left",fill="x",expand=True)
        self.gain_slider.bind("<ButtonRelease-1>",self.finish_drag)
        self.gain_text = label(controls,width=6,fg=BLUE)
        self.gain_text.pack(side="left")

        title = tk.Frame(self.root,bg=BG)
        title.pack(fill="x",padx=14,pady=(10,6))
        self.space = label(title,"",11,INK,True)
        self.space.pack(side="left")
        self.ref = label(title,"参考日志加载中",9,MUTED)
        self.ref.pack(side="right")
        area = tk.Frame(self.root,bg=BG)
        area.pack(fill="both",expand=True,padx=8)
        area.rowconfigure(0,weight=1)
        for j,name in enumerate(("正面 · XY","俯视 · XZ","C++ 预演")):
            area.columnconfigure(j,weight=1,uniform="panes")
            card = panel(area)
            card.grid(row=0,column=j,padx=4,sticky="nsew")
            head = tk.Frame(card,bg=PAPER)
            head.pack(fill="x",padx=12,pady=(9,2))
            label(head,name,11,INK,True).pack(side="left")
            if j==2:
                self.view_button = button(head,"正面  ↻",self.rotate)
                self.view_button.pack(side="right")
            else:
                label(head,"拖动目标点",9,MUTED).pack(side="right")
            plot = tk.Canvas(card,bg=PAPER,highlightthickness=0,width=100,height=120)
            plot.pack(fill="both",expand=True,padx=7)
            self.plots.append(plot)
            plot.bind("<Configure>",lambda e:self.draw())
            if j<2:
                plot.configure(cursor="crosshair")
                plot.bind("<Button-1>",lambda e,axis=j+1:self.target_start(e,axis))
                plot.bind("<B1-Motion>",self.target_drag)
                plot.bind("<ButtonRelease-1>",self.finish_drag)
            if j==0:
                self.hint = label(card,"",9,MUTED)
                self.hint.pack(pady=7)
            elif j==1:
                label(card,"蓝点为关键帧，橙圈为当前目标",9,MUTED).pack(pady=7)
            else:
                legend = tk.Frame(card,bg=PAPER)
                legend.pack(pady=7)
                label(legend,"● 原动画  ",9,MUTED).pack(side="left")
                label(legend,"● 叠加结果",9,TEAL).pack(side="left")
                self.disp = label(legend,"",9,INK)
                self.disp.pack(side="left")

    def presets(self):
        self.paths = sorted(ACTIONS.glob("*.json"))
        self.chooser["values"] = [f"{TITLES.get(p.stem,'自定义')}   /   {p.name}" for p in self.paths]
        return self.paths

    def choose(self,event):
        index = self.chooser.current()
        if index>=0: self.open(self.paths[index])

    def message(self,text,fg=RED):
        self.status.configure(text=text,fg=fg)

    def confirm(self):
        return not (self.dirty or self.draft) or messagebox.askyesno("尚未另存","放弃当前未保存的改动？",parent=self.root)

    def close(self):
        if self.session is not None:
            self.message("实机测试尚未结束。请等结果返回后再关闭，避免遗留请求。",AMBER)
            return
        if self.confirm(): self.root.destroy()

    def open(self,path=None):
        self.stop()
        if path is None:
            path = filedialog.askopenfilename(initialdir=ACTIONS,title="打开动作、人体轨迹或已完成的实机记录",
                     filetypes=[("可编辑动作","*.json *.amr *.log"),("动作","*.json"),("人体轨迹","*.amr"),("实机记录","F8-*.log")])
        if not path: return
        source=Path(path)
        importing=source.suffix.lower() in (".amr",".log")
        try:
            if importing:
                obj,info=sc.import_recording(source,self.c)
            else:
                obj=sc.load(source)
            if not self.confirm(): return
            self.obj,self.path = obj,source
            self.dirty = importing
            self.history.clear()
            keys = obj["keys"]
            self.frame = (max(keys,key=lambda k:k["offset"][1]) if obj["space"]=="shoulder" else keys[1])["frame"]
            self.changed(False)
            if importing and self.session is None:
                if info.get("source") in ("AMK1","AMK2"):
                    detail=f"已取回 {info['keys']} 个原始关键帧。"
                else:
                    detail=f"将 {info['samples']} 个样本拟合为 {info['keys']} 个关键帧，最大目标误差为臂长的 {info['max_sample_error']:.2%}。"
                self.live_info.configure(text=detail+"请另存为 JSON 后播放。",fg=BLUE)
            elif self.session is None:
                self.live_info.configure(text=LIVE_HINT,fg=MUTED)
        except FEEDBACK as exc:
            hint=("请选择完整、未撤回的 72 帧关键帧动作或实时肩部记录。" if source.suffix.lower()==".log" else
                  "无法导入轨迹，请检查是否连续、是否在右臂范围内。" if importing else "无法打开动作，请检查坐标、速度及增益。")
            self.message(hint+str(exc))
        finally:
            if self.path: self.caption()

    def reference(self,choose=False):
        self.stop()
        path = None
        if choose:
            path = filedialog.askopenfilename(initialdir=sc.ROOT,filetypes=[("实机采集","*.log")])
            if not path: return
        self.message("正在核验原动画与身体坐标…",MUTED)
        self.root.update_idletasks()
        try:
            self.c = sc.reference(path)
            self.ref.configure(text=f"参考　{self.c.path.name}　/　{self.c.version}")
            self.changed(False)
        except FEEDBACK as exc:
            if self.c is None: self.ref.configure(text="未选择参考日志")
            self.message(f"无法载入参考日志，请选择有效的 120 帧采集。{exc}")

    def save(self):
        if not self.valid or self.draft: return
        self.stop()
        path = filedialog.asksaveasfilename(initialdir=ACTIONS,defaultextension=".json",
                 initialfile=self.path.stem+"_edit.json",filetypes=[("动作","*.json")],confirmoverwrite=False)
        if not path: return
        try:
            self.path = sc.save(self.obj,path)
            self.obj = sc.load(self.path)
            self.dirty = False
            self.presets()
            self.caption()
            self.message("已另存 "+self.path.name+"。可以复制 PowerShell 测试命令。",TEAL)
            if self.session is None:
                self.live_info.configure(text="动作文件已保存。可选择实机播放次数，也可准备后按 F6 开始。",fg=TEAL)
        except FileExistsError:
            self.message("这个文件已经存在。请换一个名字，原文件不会被覆盖。")
        except FEEDBACK as exc:
            self.message(f"未能另存动作。{exc}")

    def copy(self):
        if not self.ready(): return
        try:
            path = sc.saved_path(self.obj,self.path)
            self.root.clipboard_clear()
            self.root.clipboard_append(command(path,*self.options()))
            self.message("已复制 PowerShell 命令。仅在手动执行后才会申请实机测试。",TEAL)
        except (tk.TclError,*FEEDBACK) as exc:
            self.message(f"无法复制。{exc}")

    def ready(self):
        return self.valid and not self.dirty and not self.draft and self.session is None

    def options(self):
        return self.count.current()+1,self.cue.current()==1

    def live(self):
        if not self.ready(): return
        self.stop()
        try:
            count,cue = self.options()
            self.session = sc.start_once(self.obj,self.path,count,cue)
        except (*FEEDBACK,RuntimeError) as exc:
            self.live_info.configure(text=f"未启动实机播放。{exc}",fg=RED)
            return
        self.live_name = self.path.name+f" × {count}"
        self.caption()
        hint = "准备后按 F6 开始。" if cue else "保持前台至本轮结束。"
        self.live_info.configure(text=f"{self.live_name}　·　请在 20 秒内切回游戏，"+hint,fg=AMBER)
        self.root.after(100,self.poll)

    def poll(self):
        while self.session is not None:
            try:
                state,text = self.session.get_nowait()
            except Empty:
                self.root.after(100,self.poll)
                return
            if state=="error":
                text = "未能确认播放。"+text
            elif state=="done":
                text = "已核验并恢复　·　"+text
            self.live_info.configure(text=f"{self.live_name}　·　{text}",fg={"done":TEAL,"error":RED}.get(state,AMBER))
            if state!="progress":
                self.session = None
                self.caption()

    def caption(self):
        self.chooser.set(("* " if self.dirty else "")+self.path.name)
        self.space.configure(text=SPACES[self.obj["space"]])
        self.hint.configure(text="X 向右，Y 向上，Z 向前" if self.obj["space"]!="world" else "坐标沿游戏世界轴")
        self.saver.config(state="normal" if self.valid and not self.draft else "disabled")
        state = "normal" if self.ready() else "disabled"
        self.copier.config(state=state)
        for control in (self.count,self.cue):
            control.config(state="readonly" if self.session is None else "disabled")
        count,cue=self.options()
        title=("等待 F6" if cue else "实机播放") + ("一次" if count==1 else f" {count} 遍")
        self.once.config(state=state,bg=TEAL if state=="normal" else "#e6edf5",
                         text=title if self.session is None else "实机核验中")

    def changed(self,edit=True):
        if edit: self.dirty = True
        self.valid = False
        self.points = self.summary = None
        self.track = sample_all(self.obj)
        self.caption()
        self.update_frame()
        if self.timer: self.root.after_cancel(self.timer)
        self.timer = None
        issue = warning(self.obj["space"],self.track)
        if issue:
            self.message(issue)
        elif self.c is not None:
            self.message("正在预演…",MUTED)
            self.timer = self.root.after(130,self.verify)
        else:
            self.message("请选择完整的实机参考日志后再另存。",MUTED)

    def verify(self):
        self.timer = None
        try:
            stats,points = sc.preview(self.obj,self.c)
            motion.check(stats["min_cosine"]>.75,"当前参考动作中，手腕无法稳定跟随目标方向。")
            self.points = points
            self.summary = stats
            self.valid = True
            self.message(f"预演通过　·　72 帧　　峰值腕移 {stats['peak']:.5f}　　最大角移 {stats['max_angle']:.2f}°"
                         f"　　肘部最大步长 {stats['elbow_step']:.5f}　　腕部最大步长 {stats['wrist_step']:.5f}",TEAL)
        except FEEDBACK as exc:
            reason = str(exc)
            hint = ("请重新编译 ArmPreview.exe。" if "build" in reason else
                    "动作太小，请增加目标幅度。" if "small" in reason else
                    "请缩小目标幅度、调整关键帧间距或更换参考。")
            self.message(f"预演未通过，已禁用保存。{hint}  {reason[:90]}")
        self.caption()
        self.draw()

    def checkpoint(self):
        self.stop()
        self.history.append((deepcopy(self.obj),self.frame))
        del self.history[:-40]

    def undo(self):
        if self.history:
            self.stop()
            self.obj,self.frame = self.history.pop()
            self.drag = None
            self.changed()

    def index(self):
        return next((i for i,k in enumerate(self.obj["keys"]) if k["frame"]==self.frame),None)

    def editable(self):
        self.checkpoint()
        try:
            return sc.insert(self.obj,self.frame)
        except ValueError as exc:
            self.history.pop()
            self.message(str(exc))
            return None

    def add(self):
        if self.index() is None and self.editable() is not None:
            self.changed()

    def remove(self):
        i = self.index()
        if i is None:
            self.message("请先在时间轴选中一个关键帧。")
            return
        self.checkpoint()
        try:
            idx = sc.delete(self.obj,i)
            self.frame = self.obj["keys"][idx]["frame"]
            self.changed()
        except ValueError as exc:
            self.history.pop()
            self.message(str(exc))

    def pending(self,event):
        if event.keysym in ("Return","Escape"): return
        self.draft = any(field.get()!=f"{x:.6f}" for field,x in zip(self.fields,self.track[self.frame][0]))
        if self.draft:
            self.stop()
            self.message("按回车应用坐标，或按 Esc 放弃输入。",AMBER)
        self.caption()

    def set_values(self,event=None):
        try:
            pos = [round(float(field.get()),6) for field in self.fields]
            if not all(math.isfinite(x) and abs(x)<=1 for x in pos): raise ValueError
        except ValueError:
            self.message("请输入有效的 X、Y、Z 数值。")
            return
        index = self.editable()
        if index is not None:
            self.obj["keys"][index]["offset"] = pos
            self.changed()
            self.root.focus_set()

    def change_gain(self,value):
        if not self.obj: return
        if not self.drag or self.drag[0]!="gain":
            index = self.editable()
            if index is None:
                self.gain.set(self.track[self.frame][1])
                return
            self.drag = "gain",index
        self.obj["keys"][self.drag[1]]["gain"] = round(float(value),3)
        self.changed()

    def finish_drag(self,event):
        self.drag = None

    def seek(self,frame):
        self.stop()
        self.drag = None
        self.frame = max(0,min(71,int(frame)))
        self.update_frame()

    def step_key(self,direction):
        times = [k["frame"] for k in self.obj["keys"]]
        self.seek(max((f for f in times if f<self.frame),default=0) if direction<0 else
                  min((f for f in times if f>self.frame),default=71))

    def shortcut(self,event):
        if isinstance(event.widget,(ttk.Entry,ttk.Combobox,tk.Button)): return
        if event.keysym=="space": self.play()
        else: self.seek(self.frame+(-1 if event.keysym=="Left" else 1))
        return "break"

    def stop(self):
        if self.loop is not None:
            self.root.after_cancel(self.loop)
            self.loop = None
        self.playbtn.configure(text="预演")

    def play(self):
        if self.loop is not None:
            self.stop()
            return
        if self.frame==71: self.frame = 0
        self.drag = None
        self.position = self.frame
        self.clock = time.perf_counter()
        self.playbtn.configure(text="暂停")
        self.tick()

    def tick(self):
        now = time.perf_counter()
        self.position += (now-self.clock)*60*float(self.rate.get()[:-1])
        self.clock = now
        self.frame = min(71,int(self.position))
        self.update_frame()
        if self.frame>=71: self.stop()
        else: self.loop = self.root.after(16,self.tick)

    def update_frame(self):
        if self.draft:
            self.draft = False
            self.caption()
            if self.valid: self.message("已还原当前帧坐标。",TEAL)
        p,g = self.track[self.frame]
        self.gain.set(g)
        self.gain_text.configure(text=f"{g:.3f}")
        self.frame_text.configure(text=f"{self.frame:02} / 71"+(" ◆" if self.index() is not None else ""))
        self.nkeys.configure(text=f"{len(self.obj['keys'])} / 12 键　·　拖动菱形改时间")
        for field,value in zip(self.fields,p):
            field.delete(0,"end")
            field.insert(0,f"{value:.6f}")
        self.timeline_draw()
        self.draw()

    def xframe(self,t):
        return 14+(max(self.timeline.winfo_width()-28,1)*t/71)

    def timeline_draw(self):
        if not self.obj: return
        c = self.timeline
        c.delete("all")
        left,right = self.xframe(0),self.xframe(71)
        for t in [*range(0,71,12),71]:
            x = self.xframe(t)
            c.create_line(x,4,x,65,fill=EDGE)
            c.create_text(x,75,text=str(t),font=("Consolas",9),fill=MUTED)
        curve = [(self.xframe(i),51-g*motion.ease((i+1)/18)*motion.ease((72-i)/22)*43)
                 for i,(_,g) in enumerate(self.track)]
        c.create_polygon([(left,52),*curve,(right,52)],fill="#e2f5ef")
        c.create_line(curve,fill=TEAL,width=2)
        c.create_line(left,55,right,55,fill=EDGE)
        x = self.xframe(self.frame)
        c.create_line(x,2,x,67,fill=AMBER,width=2)
        for k in self.obj["keys"]:
            x = self.xframe(k["frame"])
            active = k["frame"]==self.frame
            r = 8 if active else 6
            c.create_polygon(x-r,55,x,55-r,x+r,55,x,55+r,fill=AMBER if active else BLUE,outline=PAPER)

    def timeline_frame(self,x):
        return max(0,min(71,round((x-14)*71/max(self.timeline.winfo_width()-28,1))))

    def time_start(self,event):
        self.root.focus_set()
        for i,k in enumerate(self.obj["keys"]):
            if abs(event.x-self.xframe(k["frame"]))<=8 and abs(event.y-55)<=12:
                self.seek(k["frame"])
                self.drag = "time",i
                return
        self.drag = "seek",None
        self.seek(self.timeline_frame(event.x))

    def time_drag(self,event):
        t = self.timeline_frame(event.x)
        if not self.drag or self.drag[0]=="seek":
            self.seek(t)
            return
        typ,i = self.drag
        if typ=="time":
            self.checkpoint()
            self.drag = "moving",i
        self.frame = sc.move(self.obj,i,t)
        self.changed()

    def viewport(self,c,axis):
        w,h = max(c.winfo_width(),60),max(c.winfo_height(),60)
        if self.obj["space"]=="shoulder":
            xlo,xhi = SHOULDER[0]
            ylo,yhi = SHOULDER[axis]
            k = min((w-52)/(xhi-xlo),(h-52)/(yhi-ylo))
            return w/2-(xlo+xhi)*k/2,h/2+(ylo+yhi)*k/2,k
        return w/2,h/2,min(w-46,h-46)/.06

    def target_start(self,event,axis):
        self.root.focus_set()
        self.stop()
        ox,oy,k = self.viewport(event.widget,axis)
        def distance(p):
            return math.hypot(event.x-ox-p[0]*k,event.y-oy+p[axis]*k)
        nearest = min(self.obj["keys"],key=lambda v:distance(v["offset"]))
        if distance(self.track[self.frame][0])>9 and distance(nearest["offset"])<=10:
            self.seek(nearest["frame"])
        self.drag = "target",axis
        if distance(self.track[self.frame][0])>10:
            self.target_drag(event)

    def target_drag(self,event):
        if not self.drag: return
        if self.drag[0]=="target":
            index = self.editable()
            if index is None:
                self.drag = None
                return
            self.drag = "point",self.drag[1],index
        _,axis,i = self.drag
        ox,oy,k = self.viewport(event.widget,axis)
        pos = self.obj["keys"][i]["offset"]
        for j,value in ((0,(event.x-ox)/k),(axis,(oy-event.y)/k)):
            lo,hi = SHOULDER[j] if self.obj["space"]=="shoulder" else (-.03,.03)
            pos[j] = round(max(lo,min(hi,value)),6)
        self.changed()

    def target_draw(self,c,axis):
        c.delete("all")
        ox,oy,k = self.viewport(c,axis)
        w,h = c.winfo_width(),c.winfo_height()
        shoulder = self.obj["space"]=="shoulder"
        step = .2 if shoulder else .01
        p = self.track[self.frame][0]
        if shoulder:
            xlo,xhi = SHOULDER[0]
            ylo,yhi = SHOULDER[axis]
        else:
            xlo,ylo,xhi,yhi = -.03,-.03,.03,.03
        x1,x2,y1,y2 = ox+xlo*k,ox+xhi*k,oy-yhi*k,oy-ylo*k
        c.create_rectangle(x1,y1,x2,y2,fill="#f3f8fd",outline=EDGE)
        for n in range(-4,6):
            v = n*step
            color = "#adc2d8" if n==0 else "#e0eaf3"
            if xlo<=v<=xhi:
                x = ox+v*k
                c.create_line(x,y1,x,y2,fill=color)
                if w>240 or n%2==0:
                    c.create_text(x,y2+12,text=f"{v:g}",fill=MUTED,font=("Consolas",8))
            if ylo<=v<=yhi:
                y = oy-v*k
                c.create_line(x1,y,x2,y,fill=color)
                if h>200 or n%2==0:
                    c.create_text(x1-3,y,text=f"{v:g}",fill=MUTED,font=("Consolas",8),anchor="e")
        # Show the allowed radial band for the current value of the hidden axis.
        for limit in ((.38,.955) if shoulder else (.003,.03)):
            r2 = limit**2-p[3-axis]**2
            if r2>0:
                r = math.sqrt(r2)*k
                c.create_oval(ox-r,oy-r,ox+r,oy+r,outline="#b2c8df",dash=(3,4))
        def xy(a):
            return ox+a[0]*k,oy-a[axis]*k
        c.create_line([xy(v) for v,_ in self.track],fill="#80a9f0",width=2)
        for key in self.obj["keys"]:
            x,y = xy(key["offset"])
            dot(c,x,y,5,BLUE)
        x,y = xy(p)
        c.create_oval(x-9,y-9,x+9,y+9,outline=AMBER,width=2)
        dot(c,x,y,4,AMBER)
        c.create_text(w-4,8,text="X →",anchor="e",fill=MUTED,font=(FONT,9))
        c.create_text(4,8,text="YZ"[axis-1]+" ↑",anchor="w",fill=MUTED,font=(FONT,9))

    def rotate(self):
        self.view = (self.view+1)%3
        self.view_button.config(text=("正面  ↻","俯视  ↻","侧面  ↻")[self.view])
        self.draw()

    def compare(self,c):
        c.delete("all")
        w,h = c.winfo_width(),c.winfo_height()
        if self.points is None:
            self.disp.configure(text="")
            c.create_text(w/2,h/2,text="等待有效的动作与参考日志",fill=MUTED,font=(FONT,10))
            return
        axes = ((0,1),(0,2),(2,1))[self.view]
        projected = self.points[:,:,list(axes)]
        lo = np.minimum(projected.min(axis=(0,1)),0)
        hi = np.maximum(projected.max(axis=(0,1)),0)
        center = (lo+hi)/2
        scale = min(max(10,w-84)/max(.08,hi[0]-lo[0]),max(10,h-75)/max(.08,hi[1]-lo[1]))
        def xy(v):
            return w/2+(v[0]-center[0])*scale,h/2-(v[1]-center[1])*scale
        root = xy((0,0))
        c.create_line(10,root[1],w-10,root[1],fill=EDGE,dash=(3,4))
        c.create_line(root[0],8,root[0],h-10,fill=EDGE,dash=(3,4))
        c.create_line([xy(v) for v in projected[:,3]],fill="#b7ddd3",width=2)
        joints = [xy(p) for p in projected[self.frame]]
        for idx,color,width in ((0,"#a5b5c5",7),(2,TEAL,3)):
            a,b = joints[idx:idx+2]
            c.create_line(root,a,b,fill=color,width=width)
            for j in (a,b): dot(c,*j,8 if idx==0 else 5,color)
        dot(c,*root,6,INK)
        for (x,y),text in zip((root,*joints[2:]),("肩","肘","腕")):
            c.create_text(x+18,y,text=text,font=(FONT,10),fill=INK)
        self.disp.configure(text=f"　腕移 {math.dist(*self.points[self.frame,[1,3]]):.4f}")

    def draw(self):
        if not self.obj: return
        for j in (1,2): self.target_draw(self.plots[j-1],j)
        self.compare(self.plots[2])


if __name__=="__main__":
    import ctypes
    if hasattr(ctypes,"windll"):
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    Studio(root)
    root.mainloop()

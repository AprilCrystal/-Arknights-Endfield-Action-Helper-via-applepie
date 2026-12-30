"""Edit 72-frame actions and preview both arm links on an existing live trace."""
from bisect import bisect_left
import json
import os
from pathlib import Path
from queue import SimpleQueue
import re
import subprocess
import sys
from threading import Thread

import numpy as np

import ArmMotion as motion
from ArmTest import inspect
import TraceReport as tr


ROOT = Path(__file__).resolve().parent/"captures"


def normalized(obj):
    """Use the same quantization as the runtime's AMK1 and AMK2 payloads."""
    _,wire = motion.compile_keys(obj)
    keys = []
    for row in wire.splitlines()[1:]:
        frame,x,y,z,gain = map(int,row.split())
        keys.append(dict(frame=frame,offset=[v/1_000_000 for v in (x,y,z)],gain=gain/1000))
    return dict(space=obj["space"],keys=keys)


def load(path):
    return normalized(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def import_recording(path,reference):
    """Fit a local recording or recover a verified action, without playing it."""
    import PoseClip
    if Path(path).suffix.lower()==".log":
        clip,info=PoseClip.recover(path)
        return normalized(clip),info
    motion.check(reference is not None,"请先选择有效的实机参考日志。")
    clip,info=PoseClip.convert(Path(path).read_bytes(),reference,shoulder=True)
    return normalized(clip),info


def insert(obj,frame):
    keys = obj["keys"]
    frame = max(0,min(71,round(frame)))
    index = bisect_left([key["frame"] for key in keys],frame)
    if keys[index]["frame"]==frame:
        return index
    motion.check(len(keys)<12,"每个动作最多 12 个关键帧")
    samples = [(k["frame"],np.asarray(k["offset"],float),k.get("gain",1.)) for k in keys]
    offset,gain = motion.sample(samples,frame)
    keys.insert(index,dict(frame=frame,offset=offset.round(6).tolist(),gain=round(gain,3)))
    return index


def move(obj,index,frame):
    keys = obj["keys"]
    if 0<index<len(keys)-1:
        keys[index]["frame"] = max(keys[index-1]["frame"]+1,min(keys[index+1]["frame"]-1,round(frame)))
    return keys[index]["frame"]


def delete(obj,index):
    keys = obj["keys"]
    motion.check(0<index<len(keys)-1,"起止关键帧不能删除")
    del keys[index]
    return index


def save(obj,path):
    path = Path(path)
    motion.check(path.suffix.lower()==".json","请使用 .json 扩展名")
    text = json.dumps(normalized(obj),ensure_ascii=False,indent=2)+"\n"
    with path.open("x",encoding="utf-8") as stream:
        stream.write(text)
    return path


def saved_path(obj,path):
    path = Path(path).resolve()
    motion.check(path.suffix.lower()==".json" and path.is_file(),"动作文件不存在，请重新另存。")
    motion.check(load(path)==obj,"磁盘文件已改变。请重新打开或另存为新文件。")
    return path


def play_args(path,repeat=1,cue=False):
    motion.check(type(repeat) is int and 1<=repeat<=6,"请选择 1 至 6 遍。")
    return ["--once",str(path)]+(["--repeat",str(repeat)] if repeat>1 else [])+(["--cue"] if cue else [])


def start_once(obj,path,repeat=1,cue=False):
    """Explicit editor action. Only ArmSession owns game requests and their cleanup."""
    path = saved_path(obj,path)
    events = SimpleQueue()
    play_args(path,repeat,cue)
    Thread(target=_session,args=(path,events,repeat,cue),daemon=False).start()
    return events


def _session(path,events,repeat=1,cue=False):
    # Consume the CLI pipe off the Tk thread. A successful intermediate
    # calibration is not evidence that the requested clip played.
    stages = {"passive":"只读采样","pulse":"单帧验证","blend":"渐变验证","steer":"定向验证"}
    result = error = ""
    takes = {}
    try:
        args = [sys.executable,"-u",str(ROOT.parent/"ArmSession.py"),*play_args(path,repeat,cue)]
        with subprocess.Popen(args,cwd=ROOT.parent,stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,
                    encoding="utf-8",errors="replace",env=dict(os.environ,PYTHONIOENCODING="utf-8"),
                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
            for line in proc.stdout:
                line = line.strip()
                match = re.fullmatch(r"(F8-\d+-\d+-\d+-\d+\.log) (.+) verified (\d+) applied and restored (\d+)",line)
                if match:
                    log,step,frames,restored = match.groups()
                    if step in stages:
                        events.put(("progress",stages[step]+"通过，请保持游戏前台。"))
                    elif Path(step)==path and 96<=int(frames)<=120 and 1<=int(restored)<=72:
                        note = "提前结束，" if int(restored)<72 else ""
                        result = f"{note}{restored} 帧逐帧恢复　·　{log}"
                        takes[log]=int(restored)
                        if repeat>1:
                            result=f"{len(takes)}/{repeat} 遍，共 {sum(takes.values())} 帧逐帧恢复　·　{log}"
                            if len(takes)<repeat:
                                events.put(("progress",result))
                elif line.startswith("Waiting for F6"):
                    events.put(("progress","准备完毕。请在游戏中按 F6 开始播放，60 秒内有效，小键盘 0 取消。"))
                elif line.startswith("Using verified passive capture"):
                    events.put(("progress","已核验最近的 120 帧只读记录，正在预演动作。"))
                elif line.startswith("Passive action preview passed."):
                    events.put(("progress","只读预演通过，正在申请单帧验证。"))
                elif line.startswith("Retrying read-only"):
                    events.put(("progress","角色附件变化，正在重新采集一次只读基线。"))
                elif line.startswith("Requested "):
                    events.put(("progress","已发出本段请求，正在核对实机记录，请保持游戏前台。"))
                elif line.startswith("Prior animation preview"):
                    events.put(("progress","当前骨架预演通过，正在申请播放。"))
                elif line and not line.startswith(("F8-","usage:")):
                    error = line.partition(": error: ")[2] or line
            code = proc.wait()
        if code:
            partial=re.fullmatch(r"trial stopped \(([a-z-]+)\), verified restores (\d+)/(\d+)",error)
            if partial:
                reason,recovered,total=partial.groups()
                detail={"animation":"动画重置或求解阶段不完整","body-axes":"身体朝向失效",
                        "rig-changed":"骨架已改变","stale-receipt":"上次验证已失效",
                        "render-order":"蒙皮打包时序改变","ik-limit":"目标超出可达范围",
                        "game-thread":"游戏不在前台","no-publisher":"未找到姿态源"}.get(reason,reason)
                error=f"{detail}，已停止。当前段已核验恢复 {recovered}/{total} 帧。"
                if recovered==total=="0": error=f"{detail}，当前段没有写入。"
            if error.startswith("solver or control "):
                error="动画求解记录不完整，请待角色站稳后重新采集。"
            error = {"target change or missing actor":"角色或骨架有变化，请站稳后重新播放。",
                     "target fails passive preview":"只读预演中的手腕方向偏差过大，未申请单帧验证。",
                     "cue timed out":"60 秒内未按 F6，已取消。",
                     "game lost focus while waiting":"按键等待期间游戏失去焦点，已取消。",
                     "another ArmSession is running":"已有动作在播放，请等本轮结束。",
                     "playback withdrawn":"已提前收手，后续动作已取消。",
                     "another capture took priority":"检测到其他采集请求，已停止播放。",
                     "no complete capture appeared":"没有收到完整采集。请确认游戏在前台，换人后先按 F8。"
                    }.get(error,error)
            if repeat>1 and takes:
                complete=sum(1 for n in takes.values() if n==72)
                error=f"完成 {complete}/{repeat} 遍。"+error
            events.put(("error",error[:110] or f"测试程序退出，代码 {code}"))
        elif not result or len(takes)!=repeat or (repeat>1 and min(takes.values())<72):
            events.put(("error","未收到目标动作的恢复证明。请检查采集日志。"))
        else:
            events.put(("done",result))
    except Exception as exc:
        # Always release the editor's in-progress state on worker failure.
        events.put(("error",str(exc)[:110] or type(exc).__name__))


def reference(path=None):
    """Use only an existing, independently verified .15 through .17 capture."""
    files = [Path(path)] if path is not None else sorted(ROOT.glob("F8-*.log"),
                    key=lambda p:p.stat().st_mtime_ns,reverse=True)
    for source in files:
        try:
            clips,duplicates = tr.read_logs([source])
            motion.check(len(clips)==1 and not duplicates,"请选择一段完整 F8 日志")
            c = clips[0]
            motion.check(c.version in ("0.0.15","0.0.16","0.0.17") and len(c.rows["actor"])==1 and
                         c.rows["version"][0][-1] in ("passive-trs","bounded-ik"),
                         "需要 0.0.15 至 0.0.17 单角色实机日志")
            motion.check(inspect(c)["verified"]==120 and len(motion.calibration(c))==120,
                         "需要连续 120 帧有效的身体坐标")
            return c
        except (OSError,ValueError,KeyError,IndexError,ArithmeticError):
            if path is not None:
                raise
    raise ValueError("找不到身体坐标完整的 0.0.15 至 0.0.17 实机采集")


def preview(obj,c):
    """Return [original elbow, original wrist, overlay elbow, overlay wrist] per frame."""
    compiled = motion.compile_keys(obj)
    summary,steps = motion.preview(c,compiled,raw_steps=True)
    body = obj["space"] in ("body","shoulder")
    axes = motion.calibration(c) if body else {}
    points = np.empty((72,4,3))
    for i,row in enumerate(steps):
        f = int(row[0])
        base = motion.arm_points(tr.only(c.frames[f],tr.B))
        points[i,:2] = base
        # The numeric solver returns *world-space deltas*, wrist before elbow.
        points[i,2:] = base + np.array([row[13:16],row[10:13]])
        if body:
            points[i] = np.linalg.solve(axes[f],points[i].T).T
    return summary,points

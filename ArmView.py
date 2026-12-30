"""Build a self-contained numeric playback from verified two-mesh live traces."""
import argparse
import csv
import json
import math
from pathlib import Path
import re

import numpy as np

import ArmMotion as motion
import TraceReport as tr
import VerifyRuns as runs


ROOT = Path(__file__).resolve().parent/"captures"
NAMES = {"pulse":"单帧", "blend":"渐入渐出", "steer":"定向", "slide.json":"横移",
         "swing.json":"前后摆动", "wave.json":"左右摆动",
         "hello.json":"抬手挥手","hello-light.json":"轻抬手","hello-half.json":"半幅挥手",
         "high-wave.json":"高举挥手","raise.json":"举手停留","landmark-wave.json":"人体轨迹挥手",
         "AMR2":"实时肩部目标","tracked-wave.json":"实机跟随回放",
         "arc.json":"弧线", "reach.json":"伸手", "sweep.json":"摆腕", "AMR1":"实时输入"}


def segment(c,record,known):
    """Recompute the proof and compare with the index before using the samples."""
    row,curve = runs.audit(c,known,curves=True)
    for k in ("source","version","mode","action","actor","status","verified_frames","meshes",
              "applied","restored","withdrawn","active_packed"):
        motion.check(record[k]==str(row.get(k,"")),f"{c.path.name}: stale {k}")
    motion.check(row["status"]=="verified" and row["verified_frames"]==120 and row["applied"]>0
                 and row["meshes"]==2 and row["active_packed"]==row["applied"]*2,"missing proof")
    for k in ("mesh_error","undo_error","mesh_peak"):
        motion.check(math.isclose(float(record[k]),row[k],abs_tol=1.e-12),f"stale {k}")
    samples = {(k.frame,k.mesh):k for k in c.skins}
    metrics = {(r["frame"],r["mesh"]):r for r in curve}
    meshes = sorted({k.mesh for k in c.skins})
    motion.check(len(meshes)==2 and len(samples)==len(metrics)==240,"missing mesh")
    controls = {int(x[2]):x for x in c.rows["ik-control"]}
    inputs = {int(x[2]):x for x in c.rows["pose-input"]}
    frames = []
    stop,cause = None,""
    start = tr.only(c.frames[c.start],tr.B).tick
    for f in range(c.start,c.end):
        points = c.frames[f]
        bp = tr.only(points,tr.B)
        base = motion.arm_points(bp)
        t = round((bp.tick-start)*1000/c.freq,4)
        motion.check(not frames or t>frames[-1]["t"],"non-increasing animation clock")
        on = f in c.ik_apply
        applied = motion.arm_points(tr.only(points,"IK.Applied")) if on else base
        restored = motion.arm_points(tr.only(points,"IK.Restored")) if on else None
        undo = max(np.linalg.norm(restored-base,axis=1)) if on else None
        parent = np.array(bp.parent_basis).reshape(3,3,order="F")
        rendered,errors = [],[]
        for mesh in meshes:
            # Subtract the upper-arm pivot in renderer space. The shoulder's
            # linear transform cancels the common renderer basis and scale.
            m = tr.skin_worlds(c,samples[f,mesh])
            links = np.column_stack([m[i][:3,3]-m[1][:3,3] for i in (2,3)])
            arm = (parent@np.linalg.solve(m[0][:3,:3],links)).T
            err = max(np.linalg.norm(arm-applied,axis=1))
            r = metrics[f,mesh]
            motion.check(err<=tr.LOCAL_EPS and abs(err-r["max_error"])<1.e-12 and
                         abs(np.linalg.norm(arm[1]-base[1])-r["wrist"])<1.e-12 and
                         (not on or undo<=tr.LOCAL_EPS and abs(undo-r["undo_error"])<1.e-12),
                         f"trajectory mismatch at {f}")
            rendered.append(arm.round(11).tolist())
            errors.append(float(err))
        age = score = None
        if f in inputs:
            raw = inputs[f]
            age = int(raw[4])-int(raw[6]) if int(raw[5]) else None
            score = round(float(raw[7]),4)
        if stop is None and f in controls and controls[f][11]=="1":
            stop = f-c.start
            cause = ("手动撤回" if controls[f][7]=="1" else
                     "低置信度" if score is not None and score<.6 else
                     "输入超时" if age is not None and age>125 else "撤回")
        frames.append(dict(t=t,w=c.ik_apply[f][6] if on else 0,p=base.round(11).tolist(),
                           m=rendered,e=errors,u=undo,age=age,score=score))
    key = row["action"] or row["mode"]
    return dict(source=row["source"],id=int(c.cid),name=NAMES.get(key,key),first=c.start,
                action=key,space=row["space"],
                count=row["applied"],end=max(c.ik_apply)-c.start,stop=stop,cause=cause,
                peak=row["mesh_peak"],undo=row["undo_error"],frames=frames)


def load(pid=None,folder=ROOT):
    with (folder/"Verified.tsv").open(encoding="utf-8",newline="") as stream:
        entries = [r for r in csv.DictReader(stream,delimiter="\t") if r["status"]=="verified"
                   and r["meshes"]=="2" and int(r["applied"])>0
                   and re.fullmatch(r"F8-\d{8}-\d{6}-\d+-\d+\.log",r["source"])]
    motion.check(entries,"no verified actions in Verified.tsv")
    if pid is None:
        pid = int(max(r["source"] for r in entries).split("-")[-2])
    clips,seen,known = [],set(),runs.actions()
    for r in entries:
        if int(r["source"].split("-")[-2])!=pid: continue
        cs,duplicates = tr.read_logs([folder/r["source"]])
        motion.check(len(cs)==1 and not duplicates and cs[0].digest not in seen,"duplicate capture")
        seen.add(cs[0].digest)
        clips.append(segment(cs[0],r,known))
    motion.check(clips,"no verified actions for this PID")
    return clips


def render(clips):
    data = json.dumps(clips,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return HTML.replace("/*SAMPLES*/",data.replace("<","\\u003c"))


HTML = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>ActionMod · 右臂实测回放</title>
<style>
*{box-sizing:border-box}
:root{color-scheme:dark;--dim:#a6b7c8;--ink:#edf5ff;--line:#314055;--blue:#79acff;--mint:#53e0c2;--warm:#ffc477}
body{margin:0;background:#0b111c;color:var(--ink);font:14px/1.55 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1060px,95%);margin:24px auto}
header,.row,.controls,.legend,footer{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
header,footer,.row{justify-content:space-between}
h1{font-size:25px;font-weight:650;margin:0}h2{font-size:14px;margin:0;font-weight:550}
small,.dim,footer{font-size:12px;color:var(--dim)}.brand{font:600 11px monospace;letter-spacing:2px;color:var(--mint)}
button,select{font:inherit;background:#182539;min-height:34px;color:inherit;cursor:pointer;border:1px solid #394963;padding:4px 11px;border-radius:7px}
button:hover,select:hover{background:#213450;border-color:var(--blue)}
button:disabled{opacity:.4;cursor:default}button#play{background:var(--mint);color:#062a27;border:0;font-weight:600;min-width:78px}
select#clip{min-width:220px}.number{font-family:Consolas,monospace}
.box{background:#111c2c;border:1px solid #26354a;border-radius:14px;margin:14px 0;overflow:hidden}
.scene{display:grid;grid-template-columns:1.5fr minmax(340px,1fr)}
aside,article,.timeline{padding:16px 19px}
article{min-width:0}aside{border-left:1px solid var(--line);display:flex;flex-direction:column;justify-content:space-between;gap:10px}
.legend{gap:15px;color:var(--dim);font-size:12px}.dot{display:inline-block;margin-right:6px;width:9px;height:9px;border-radius:50%}
.a{color:var(--blue)}.b{color:var(--mint)}.warm{color:var(--warm)}.dot{background:currentColor}
canvas{display:block;width:100%}#bones{height:300px}#plot{height:130px;cursor:crosshair;touch-action:none}
#state{color:var(--mint);font-size:15px}.metric{font:500 30px/1.2 Consolas,monospace}
table{width:100%;border-collapse:collapse}td,th{padding:6px 0;text-align:right;border-top:1px solid var(--line);font-size:13px}
th{font-weight:400;text-align:left;color:var(--dim)}td{font-family:Consolas,monospace}
#notice{border-left:3px solid var(--warm);padding-left:10px;font-size:13px;color:#ffe0b9}
#notice[hidden]{display:none}#slider{accent-color:var(--mint);width:100%;cursor:pointer;margin:6px 0 12px}
#detail{margin-top:6px}#source{word-break:break-all}#counter{margin-left:auto}
@media(max-width:760px){main{margin:12px auto}.scene{display:block}aside{border:0;border-top:1px solid var(--line)}
aside,article,.timeline{padding:12px}#bones{height:260px}button,select{padding:3px 8px}.legend{gap:8px}}
</style>
<main>
<header><div><div class="brand">ACTIONMOD　/　LIVE TRACE</div><h1>右臂实测回放</h1></div>
<div><label for="clip" class="dim">动作段　</label><select id="clip"></select></div></header>
<section class="box scene">
<article>
<div class="row"><div class="legend"><span><i class="dot"></i>原动画</span><span><i class="dot a"></i>网格 A</span><span><i class="dot b"></i>网格 B</span></div>
<div><select id="plane" aria-label="投影方向"><option value="3">斜视</option><option value="0">XY</option><option value="1">ZY</option><option value="2">XZ</option></select>
<select id="zoom" aria-label="仅放大位移"><option value="1">原比例</option><option value="4" selected>位移 ×4</option><option value="8">位移 ×8</option><option value="16">位移 ×16</option></select></div></div>
<canvas id="bones" aria-label="上臂起点、肘和腕的相对位置对比"></canvas>
<small>上臂起点固定。两组蒙皮独立反解，重合处以双色线呈现。放大仅影响图形。</small>
</article>
<aside>
<div class="row"><h2 id="state"></h2><span id="count" class="dim"></span></div>
<div><div class="dim">当前腕移　·　游戏单位</div><div class="metric" id="delta"></div><small id="peak"></small></div>
<table><thead><tr><th>当帧对照</th><td class="a">网格 A</td><td class="b">网格 B</td></tr></thead>
<tbody id="stats"></tbody></table>
<div class="row"><span class="dim">恢复后最大残差</span><span class="number" id="undo"></span></div>
<div class="row"><span class="dim">本段恢复峰值</span><span class="number" id="worst"></span></div>
<div id="notice" hidden></div>
<small id="input"></small>
</aside>
</section>
<section class="box timeline">
<div class="row"><div class="legend"><span><i class="dot b"></i>腕移</span><span><i class="dot a"></i>权重</span><span><i class="dot warm"></i>撤回区间</span></div>
<div class="number" id="weight"></div></div>
<canvas id="plot" aria-label="腕移与权重随实测时间变化，点击可跳转至对应帧"></canvas>
<input type="range" id="slider" min="0" max="119" step="1" aria-label="逐帧定位">
<div class="controls"><button id="play">播放</button><button id="prev">上一帧</button><button id="next">下一帧</button>
<button id="max">到峰值</button><button id="cut" hidden>到撤回</button>
<select id="speed" aria-label="回放速度"><option value="0.1">0.1×</option><option value="0.25" selected>0.25×</option><option value="0.5">0.5×</option><option value="1">1×</option></select>
<span id="counter" class="number"></span></div>
<div id="detail" class="dim"></div>
</section>
<footer><span id="source"></span><span>仅含已核验的 CPU 蒙皮数值。左右键逐帧，空格播放或暂停。</span></footer>
</main>
<script>
"use strict";
const clips=/*SAMPLES*/;
const $=id=>document.getElementById(id), set=(id,x)=>{$(id).textContent=x};
const white="#d8e2ef",muted="#94a7bd",blue="#79acff",mint="#53e0c2",amber="#ffc477",grid="#253348";
const d=(a,b)=>Math.hypot(...a.map((v,i)=>v-b[i])), sci=x=>x==null?"—":x===0?"0":x.toExponential(2);
const delta=(f,j)=>f.m.map(m=>d(m[j],f.p[j]));
const wrist=f=>Math.max(...delta(f,1));
let clip,frames,i=0,peak,scale,mid,playing=false,clock=0,position=0,raf=0;

function context(id){
 const el=$(id),w=el.clientWidth,h=el.clientHeight,k=Math.max(1,window.devicePixelRatio||1);
 if(el.width!==Math.round(w*k)||el.height!==Math.round(h*k)){el.width=Math.round(w*k);el.height=Math.round(h*k)}
 const ctx=el.getContext("2d");
 ctx.setTransform(k,0,0,k,0,0);ctx.clearRect(0,0,w,h);ctx.lineCap="round";ctx.lineJoin="round";
 return {ctx,w,h};
}
function line(ctx,p,color,n=1,dashes=[]){
 ctx.beginPath();ctx.setLineDash(dashes);
 p.forEach(([x,y],j)=>j?ctx.lineTo(x,y):ctx.moveTo(x,y));
 ctx.strokeStyle=color;ctx.lineWidth=n;ctx.stroke();ctx.setLineDash([]);
}
function point(ctx,[x,y],color,r){
 ctx.fillStyle=color;ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fill();
}
function label(ctx,s,x,y,color=muted,align="left"){
 ctx.font="12px Segoe UI,Microsoft YaHei,sans-serif";ctx.fillStyle=color;ctx.textAlign=align;ctx.fillText(s,x,y);
}
function project([x,y,z]){
 return [[x,-y],[z,-y],[x,-z],[.8*x-.6*z,-.96*y+.28*(.6*x+.8*z)]][+$("plane").value];
}
function pose(f){
 const factor=+$("zoom").value;
 return [f.p,...f.m.map(m=>m.map((p,j)=>p.map((v,k)=>f.p[j][k]+(v-f.p[j][k])*factor)))];
}
function fit(){
 const a=[[0,0],...frames.flatMap(f=>pose(f).flat().map(project))];
 const bounds=[0,1].map(j=>{
   const values=a.map(v=>v[j]); return [Math.min(...values),Math.max(...values)];
 });
 mid=bounds.map(([lo,hi])=>(lo+hi)/2);
 scale=Math.min(...bounds.map(([lo,hi],j)=>(Math.max(20,(j?$("bones").clientHeight:$("bones").clientWidth)-82))/Math.max(.03,hi-lo)));
}
function bones(f){
 const {ctx,w,h}=context("bones");
 const xy=v=>project(v).map((a,j)=>(j?h:w)/2+(a-mid[j])*scale);
 const root=xy([0,0,0]),arms=pose(f).map(link=>[root,...link.map(xy)]);
 const spacing=.05*scale;
 for(let x=root[0]%spacing;x<w;x+=spacing)line(ctx,[[x,12],[x,h-15]],grid);
 for(let y=root[1]%spacing;y<h-12;y+=spacing)if(y>12)line(ctx,[[0,y],[w,y]],grid);
 line(ctx,arms[1],blue,7);line(ctx,arms[2],mint,3);line(ctx,arms[0],white,1.8,[5,5]);
 for(const j of [1,2]){
   point(ctx,arms[1][j],blue,7);point(ctx,arms[2][j],mint,4);point(ctx,arms[0][j],white,2.6);
 }
 point(ctx,root,white,4.5);
 ["肩","肘","腕"].forEach((s,j)=>label(ctx,s,arms[0][j][0]+11,arms[0][j][1]+4,white));
 label(ctx,"每格 0.05",6,h-1);
}
function plot(){
 const {ctx,w,h}=context("plot"),span=frames.at(-1).t,x=j=>8+(w-16)*frames[j].t/span,y=v=>h-20-(h-35)*v;
 if(clip.stop!=null){
   const a=x(clip.stop),b=x(clip.end+1);
   ctx.fillStyle="rgba(255,196,119,.12)";ctx.fillRect(a,5,b-a,h-24);
   line(ctx,[[a,8],[a,h-20]],amber,1.5,[4,3]);
   label(ctx,clip.cause,a+5,15,amber);
 }
 for(const v of [0,.5,1])line(ctx,[[8,y(v)],[w-8,y(v)]],grid);
 line(ctx,frames.map((f,j)=>[x(j),y(f.w)]),blue,1.7);
 line(ctx,frames.map((f,j)=>[x(j),y(wrist(f)/clip.peak)]),mint,2.2);
 line(ctx,[[x(i),8],[x(i),h-18]],white);
 point(ctx,[x(i),y(wrist(frames[i])/clip.peak)],mint,4);
 label(ctx,"0 ms",8,h-3);label(ctx,Math.round(span)+" ms",w-8,h-3,muted,"right");
 label(ctx,"腕移按本段峰值归一化",w/2,h-3,muted,"center");
}
function draw(){
 const f=frames[i],on=f.u!=null,fade=clip.stop!=null&&i>=clip.stop;
 bones(f);plot();
 set("state",on?(fade?"正在撤回":"已叠加并逐关节恢复"):i>clip.end?"已回到原动画":"原动画");
 set("delta",wrist(f).toFixed(7));set("peak","取两网格较大值　·　本段峰值 "+clip.peak.toFixed(7));
 const rows=[delta(f,0).map(v=>v.toFixed(7)),delta(f,1).map(v=>v.toFixed(7)),f.e.map(sci)];
 const labels=["肘移","腕移","蒙皮与写后姿态误差"];
 if(!on)labels[2]="蒙皮与原姿态误差";
 $("stats").innerHTML=rows.map(([a,b],j)=>"<tr><th>"+labels[j]+"</th><td>"+a+"</td><td>"+b+"</td></tr>").join("");
 set("undo",sci(f.u));set("weight","权重 "+(f.w*100).toFixed(1)+"%");
 set("counter","游戏帧 "+(clip.first+i)+"　"+(i+1)+" / "+frames.length);
 set("input",f.score==null?"":(f.age==null?"无新样本":"样本年龄 "+f.age+" ms")+"　置信度 "+f.score.toFixed(2));
 set("detail",f.t.toFixed(1)+" ms　·　"+(on?"已核对两网格的肘腕位置，恢复误差取肘腕较大值。":"此帧没有写入，恢复误差留空。"));
 $("slider").value=i;$("prev").disabled=i===0;$("next").disabled=i===frames.length-1;
}

function pause(){
 playing=false;cancelAnimationFrame(raf);set("play",i===frames?.length-1?"重播":"播放");
}
function jump(j){
 i=Math.max(0,Math.min(frames.length-1,j));pause();draw();
}
function tick(now){
 if(!playing)return;
 position+=Math.max(0,now-clock)*Number($("speed").value);clock=now;
 const prev=i;
 while(i+1<frames.length&&frames[i+1].t<=position)i++;
 if(i!==prev)draw();
 if(i===frames.length-1)pause();else raf=requestAnimationFrame(tick);
}
function play(){
 if(playing){pause();return}
 if(i===frames.length-1)jump(0);
 position=frames[i].t;clock=performance.now();playing=true;set("play","暂停");raf=requestAnimationFrame(tick);
}
function select(){
 clip=clips[+$("clip").value];frames=clip.frames;
 $("zoom").value=clip.space==="shoulder"?"1":"4";
 peak=frames.reduce((p,f,j)=>wrist(f)>wrist(frames[p])?j:p,0);
 $("slider").max=frames.length-1;
 set("source",clip.source);set("count","叠加 "+clip.count+" 帧　恢复 "+clip.count+" 帧");
 set("worst",sci(clip.undo));$("notice").hidden=$("cut").hidden=clip.stop==null;
 if(clip.stop!=null){
    const a=frames[clip.stop],first=clip.first+clip.stop;
    set("notice",first+" 帧"+clip.cause+(clip.cause==="输入超时"?"（"+a.age+" ms）":"")
        +"，从 "+(clip.first+clip.end+1)+" 帧起停止叠加。");
 }
 fit();jump(peak);
}
clips.forEach((c,j)=>$("clip").add(new Option("#"+c.id+"　"+c.name+(c.cause?" · "+c.cause:""),j)));
const wave=clips.findIndex(c=>c.action==="hello.json"&&c.count===72);
$("clip").value=wave>=0?wave:Math.max(0,clips.findIndex(c=>c.cause==="输入超时"));
$("clip").onchange=select;
$("slider").oninput=e=>jump(+e.target.value);
$("play").onclick=play;$("prev").onclick=()=>jump(i-1);$("next").onclick=()=>jump(i+1);
$("max").onclick=()=>jump(peak);$("cut").onclick=()=>jump(clip.stop);
$("plot").onpointerdown=e=>{
 const t=(e.offsetX-8)/($("plot").clientWidth-16)*frames.at(-1).t;
 jump(frames.reduce((p,f,j)=>Math.abs(f.t-t)<Math.abs(frames[p].t-t)?j:p,0));
};
$("zoom").onchange=$("plane").onchange=window.onresize=()=>{fit();draw()};
window.onkeydown=e=>{
 if(e.target.tagName==="SELECT"||e.altKey||e.ctrlKey||e.metaKey)return;
 if(e.key==="ArrowLeft")jump(i-1);
 else if(e.key==="ArrowRight")jump(i+1);
 else if(e.code==="Space"&&e.target.tagName!=="BUTTON"){if(!e.repeat)play()}
 else return;
 e.preventDefault();
};
select();
</script>
</html>"""


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid",type=int,help="default to the latest verified two-mesh session")
    args = parser.parse_args()
    try:
        clips = load(args.pid)
        (ROOT/"ArmView.html").write_text(render(clips),encoding="utf-8")
        print("ArmView.html",len(clips),"traces,",sum(c["count"] for c in clips),"overlays,",
              "max restore error",max(c["undo"] for c in clips))
    except (OSError,ValueError,KeyError,IndexError) as exc:
        parser.error(str(exc))

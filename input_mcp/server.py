"""Local stdio MCP. Visible game only, global keys, no process handle."""
import base64
import ctypes as C
from ctypes import wintypes as W
import io
import json
from pathlib import Path
import re
import sys
import time

root=Path(__file__).resolve().parents[1]
keys={**{k:ord(k) for k in 'WASDQ1234'},'Enter':13,'Space':32,'Escape':27,'F8':0x77,'LeftAlt':0xa4,
      **{'Num'+str(i):0x60+i for i in (0,2,4,6,7,8,9)},'Num+':0x6b,'Num-':0x6d,'LeftButton':1}
versions=('2025-11-25','2025-06-18','2025-03-26','2024-11-05')
tools=[
    dict(name='screenshot',description='查看前台终末地窗口缩略图和进程号。',inputSchema={
        'type':'object','properties':{},'additionalProperties':False},annotations={'readOnlyHint':True}),
    dict(name='press',description='在前台终末地窗口全局按住一个测试按键，自动松开。LeftAlt 按住至少 250 毫秒时尝试抓取一帧。左键只在截图确认的当前指针位置可用。未观测到按下或失焦时返回错误；按键被观测到后也需用画面或日志确认。',inputSchema={
        'type':'object','properties':{'pid':{'type':'integer','minimum':1},'key':{'type':'string','enum':list(keys)},
        'ms':{'type':'integer','minimum':30,'maximum':2500,'default':100},
        'format':{'type':'string','enum':['scan','vk'],'default':'scan'},
        'cursor':{'type':'array','items':{'type':'integer'},'minItems':2,'maxItems':2}},
        'required':['pid','key'],'additionalProperties':False})]

# INPUT is a tagged union. No absolute positioning or window messages.
class Keyboard(C.Structure):
    _fields_=[('vk',W.WORD),('scan',W.WORD),('flags',W.DWORD),('time',W.DWORD),('extra',C.c_size_t)]
class Mouse(C.Structure):
    _fields_=[('x',W.LONG),('y',W.LONG),('data',W.DWORD),('flags',W.DWORD),('time',W.DWORD),('extra',C.c_size_t)]
class Payload(C.Union):
    _fields_=[('keyboard',Keyboard),('mouse',Mouse)]
class Input(C.Structure):
    _fields_=[('type',W.DWORD),('payload',Payload)]
assert C.sizeof(Input)==(40 if C.sizeof(C.c_void_p)==8 else 28)
user=C.WinDLL('user32',use_last_error=True)
def bind(name,ret,*args):
    f=getattr(user,name)
    f.restype=ret
    f.argtypes=args
    return f
foreground=bind('GetForegroundWindow',W.HWND)
process=bind('GetWindowThreadProcessId',W.DWORD,W.HWND,C.POINTER(W.DWORD))
title=bind('GetWindowTextW',C.c_int,W.HWND,W.LPWSTR,C.c_int)
window_class=bind('GetClassNameW',C.c_int,W.HWND,W.LPWSTR,C.c_int)
is_iconic=bind('IsIconic',W.BOOL,W.HWND)
held=bind('GetAsyncKeyState',C.c_short,C.c_int)
scan_code=bind('MapVirtualKeyW',W.UINT,W.UINT,W.UINT)
send=bind('SendInput',W.UINT,W.UINT,C.POINTER(Input),C.c_int)
get_cursor=bind('GetCursorPos',W.BOOL,C.POINTER(W.POINT))
window_at=bind('WindowFromPoint',W.HWND,W.POINT)
to_client=bind('ScreenToClient',W.BOOL,W.HWND,C.POINTER(W.POINT))
client_rect=bind('GetClientRect',W.BOOL,W.HWND,C.POINTER(W.RECT))
to_screen=bind('ClientToScreen',W.BOOL,W.HWND,C.POINTER(W.POINT))
def pointer(h):
    point,rect=W.POINT(),W.RECT()
    if not get_cursor(C.byref(point)) or window_at(point)!=h: return None
    if not to_client(h,C.byref(point)) or not client_rect(h,C.byref(rect)): return None
    if not (0<=point.x<rect.right and 0<=point.y<rect.bottom): return None
    return [point.x,point.y]
def active():
    h=foreground()
    pid=W.DWORD()
    if not h or is_iconic(h) or not process(h,C.byref(pid)):
        raise RuntimeError('当前桌面没有可见的游戏前台窗口')
    return h,pid.value

def game(expected=None):
    h,pid=active()
    log=(root/'captures'/'startup.log').read_text(encoding='utf-8')
    owners=re.findall(r'(?m)^0\.\d+\.\d+\|pid=(\d+)\|[^\n]*\|GameApp.Update=0\|bound=1$',log)
    if not owners or pid!=int(owners[-1]) or (expected is not None and pid!=expected):
        raise RuntimeError('前台进程与当前 ActionMod 不符，已取消')
    label=C.create_unicode_buffer(256)
    title(h,label,len(label))
    if label.value!='Endfield': raise RuntimeError('前台不是 Endfield 主窗口')
    window_class(h,label,len(label))
    if label.value!='UnityWndClass': raise RuntimeError('前台窗口类型不符 '+label.value)
    return h,pid

def grab_frame(expected=None):
    from PIL import ImageGrab
    h,pid=game(expected)
    origin,rect=W.POINT(),W.RECT()
    if not client_rect(h,C.byref(rect)) or not to_screen(h,C.byref(origin)):
        raise RuntimeError('未能确定游戏画面边界')
    x,y=origin.x,origin.y
    for u in (.1,.5,.9):
        for v in (.1,.5,.9):
            if window_at(W.POINT(x+round(u*rect.right),y+round(v*rect.bottom)))!=h:
                raise RuntimeError('游戏窗口被其他窗口遮挡')
    frame=ImageGrab.grab(bbox=(x,y,x+rect.right,y+rect.bottom),all_screens=True)
    if game()!=(h,pid): raise RuntimeError('抓图时前台已改变')
    return frame,dict(pid=pid,window=h,cursor=pointer(h))

def encode_frame(frame,meta):
    size=frame.size
    frame.thumbnail((1024,640))
    buf=io.BytesIO()
    frame.save(buf,format='PNG')
    return [{'type':'text','text':json.dumps(dict(meta,size=size))},
            {'type':'image','mimeType':'image/png','data':base64.b64encode(buf.getvalue()).decode()}]

def screenshot():
    return encode_frame(*grab_frame())

def key_event(scan,up,vk=0):
    if scan is None:
        item=Input(0,Payload(mouse=Mouse(0,0,0,4 if up else 2,0,0)))
    elif vk:
        item=Input(1,Payload(keyboard=Keyboard(vk,scan&0xff,2 if up else 0,0,0)))
    else:
        flags=8 | (1 if scan&0xff00==0xe000 else 0) | (2 if up else 0)
        item=Input(1,Payload(keyboard=Keyboard(0,scan&0xff,flags,0,0)))
    C.set_last_error(0)
    if send(1,C.byref(item),C.sizeof(item))!=1:
        raise RuntimeError('SendInput rejected '+('up' if up else 'down')+' (Win32 '+str(C.get_last_error())+')')

def press(pid,key,ms=100,cursor=None,format='scan'):
    if type(pid) is not int or pid<=0 or key not in keys or type(ms) is not int or not 30<=ms<=2500:
        raise ValueError('无效的游戏进程、按键或时长')
    target=game(pid)
    if format not in ('scan','vk') or (format=='vk' and key=='LeftButton'): raise ValueError('无效的按键格式')
    vk=keys[key]
    if any(held(code)&0x8000 for code in (vk,16,17,18,91,92)):
        raise RuntimeError('用户已按下该键或修饰键')
    if key=='LeftButton':
        if ms>250 or not cursor or cursor!=pointer(target[0]): raise RuntimeError('指针位置已改变或未核对')
        scan=None
    else:
        scan=scan_code(vk,4)
        if not scan: raise RuntimeError('当前键盘布局无此按键')
    photo=None
    want_photo=key=='LeftAlt' and ms>=250
    if key=='LeftAlt':
        if any(held(code)&0x8000 for code in (9,27,0x73,13,32,1,2)):
            raise RuntimeError('有其他按键按下，已取消左 Alt')
        if want_photo:
            from PIL import ImageGrab  # Load before the key goes down.
    if active()!=target: raise RuntimeError('按键前焦点已改变')
    started=time.monotonic()
    interrupted=False
    seen=False
    def event(up):
        if format=='vk': key_event(scan,up,vk)
        else: key_event(scan,up)
    event(False)
    try:
        while (left:=ms/1000-(time.monotonic()-started))>0:
            seen|=bool(held(vk)&0x8000)
            if active()!=target:
                interrupted=True
                break
            if want_photo and photo is None and seen and time.monotonic()-started>=.12:
                photo=grab_frame(pid)
                continue
            time.sleep(min(left,.012))
    finally:
        event(True)
    return [{'type':'text','text':json.dumps(dict(pid=pid,key=key,held_ms=round(1000*(time.monotonic()-started)),
                                                   format=format,released=True,observed=seen,focusLost=interrupted))}]+(
                encode_frame(*photo) if photo and not interrupted else [])

def handle(message):
    if not isinstance(message,dict) or 'id' not in message: return
    reply=dict(jsonrpc='2.0',id=message['id'])
    method=message.get('method')
    args=message.get('params',{})
    if method=='initialize':
        version=args.get('protocolVersion')
        reply['result']=dict(protocolVersion=version if version in versions else versions[0],
            capabilities={'tools':{'listChanged':False}},serverInfo={'name':'actionmod-input','version':'1.2.0'})
    elif method=='ping': reply['result']={}
    elif method=='tools/list': reply['result']={'tools':tools}
    elif method=='tools/call':
        try:
            fn={'screenshot':screenshot,'press':press}[args['name']]
            reply['result']={'content':fn(**args.get('arguments',{}))}
            if args['name']=='press':
                state=json.loads(reply['result']['content'][0]['text'])
                if not state['observed'] or state['focusLost']: reply['result']['isError']=True
        except Exception as exc:
            reply['result']={'isError':True,'content':[{'type':'text','text':str(exc)}]}
    else: reply['error']={'code':-32601,'message':'Method not found'}
    return reply

if __name__=='__main__':
    for line in sys.stdin.buffer:
        try: response=handle(json.loads(line))
        except (ValueError,AttributeError,TypeError):
            response={'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}
        if response is not None: print(json.dumps(response,separators=(',',':')),flush=True)


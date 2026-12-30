"""Verify F8 in this test's own short-lived window. Never target other apps."""
import os
import time
import tkinter as tk
import threading
import server

def test():
    previous=server.game()
    root=tk.Tk()
    root.title('ActionMod • Local F8 test')
    root.geometry('+380+220')
    root.attributes('-topmost',True)
    tk.Button(root,text='ActionMod   /   点击测试 F8   /   自动关闭',command=root.focus_set,padx=20,pady=20).pack()
    events=[]
    root.bind('<KeyPress-F8>',lambda e:events.append('down'))
    root.bind('<KeyRelease-F8>',lambda e:events.append('up'))
    root.update()
    root.focus_force()
    ready=time.monotonic()+90
    while time.monotonic()<ready:
        root.update()
        if server.active()[1]==os.getpid(): break
        time.sleep(.03)
    root.update()
    target=server.active()
    def check_self(pid):
        if target[1]!=os.getpid() or pid!=target[1] or server.active()!=target or target==previous:
            raise RuntimeError('测试窗口没有前台焦点，不发送按键')
        return target
    check_self(os.getpid())
    original=server.game
    server.game=check_self
    states=[]
    def worker():
        try:
            states.extend(server.press(os.getpid(),'F8',150))
        except Exception as error:
            states.append(str(error))
    sender=threading.Thread(target=worker)
    try:
        sender.start()
        deadline=time.monotonic()+2
        while (sender.is_alive() or len(events)<2) and time.monotonic()<deadline:
            root.update()
            time.sleep(.01)
        sender.join()
        print(states,events)
        if events!=['down','up']: raise RuntimeError('Missing F8 transitions')
    finally:
        server.game=original
        root.destroy()

if __name__=='__main__': test()

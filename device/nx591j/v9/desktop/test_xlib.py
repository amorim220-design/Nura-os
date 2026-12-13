"""Exercise Xlib on our own unmapped parent and child. Never set input focus."""
import ctypes as C
import runpy
from pathlib import Path
m=runpy.run_path(str(Path(__file__).with_name("desktop.py")))
b=object.__new__(m['X11Backend'])
x=b.x11=C.CDLL("libX11.so.6")
b._bind_x11()
d=b.dpy=x.XOpenDisplay(None)
if not d:
    raise SystemExit("SKIP: no X server")
x.XCloseDisplay.argtypes=[C.c_void_p]
x.XChangeProperty.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.c_void_p,C.c_int]
try:
    root=x.XRootWindow(d,x.XDefaultScreen(d))
    b.root=x.XCreateSimpleWindow(d,root,0,0,800,600,0,0,0)
    b.taskbar_win=x.XCreateSimpleWindow(d,b.root,0,0,800,50,0,0,0)
    wid=x.XCreateSimpleWindow(d,b.root,0,0,500,100,0,0,0)
    c=m['Clients'](b)
    try:
        cls=b'matchbox-keyboard\0Matchbox-keyboard\0'
        x.XChangeProperty(d,wid,c.atoms[b'WM_CLASS'],31,8,0,cls,len(cls))
        pid=C.c_ulong(123)
        x.XChangeProperty(d,wid,c.atoms[b'_NET_WM_PID'],6,32,0,C.byref(pid),1)
        assert c.children()=={b.taskbar_win,wid}
        assert c.find(c.children(),123,True)==wid
        assert not c.find(c.children(),999,True)
        assert c.place(wid,(10,30,600,200),True)
        assert c.place(wid,None,False)
        assert not c.bad
        print("PASS libX11, hidden test parent: query, WM_CLASS, PID, map, resize, raise, unmap")
    finally:
        x.XSetErrorHandler(c.previous)
finally:
    x.XCloseDisplay(d)

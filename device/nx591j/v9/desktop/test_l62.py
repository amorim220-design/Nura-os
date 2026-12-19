"""Local regression suite. No external processes, display or hardware required."""
import ast
import ctypes
import hashlib
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock


here = Path(__file__).resolve().parent
base = here.parent / 'src'
source = (here/'desktop.py').read_bytes()
compile(source, 'desktop.py', 'exec')
def extract(file, names):
    tree = ast.parse(file.read_bytes())
    nodes = [n for n in ast.walk(tree) if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in names]
    nodes += [n for n in tree.body if isinstance(n,ast.Assign) and any(
        isinstance(t,ast.Name) and t.id=='_CHROMIUM_ENV_ALLOW' for t in n.targets)]
    assert len([n for n in nodes if not isinstance(n,ast.Assign)]) == len(names)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(file),'exec'),globals())

now = 10.1
time = NS(time=lambda:now,monotonic=lambda:now)
bar_h, DESK_W, DESK_H = 64,1920,1080
extract(base/'nura_window.py',['Widget','App','Window'])
nura_window = NS(App=App,Window=Window)
extract(base/'nura_shell.py',['NuraShell'])
BaseShell = NuraShell
extract(here/'desktop.py',['XVisual','Clients','X11Backend','patch_window_controls','ChromiumEmbedApp','UnifiedWindowsShell','_terminate_later','_reap_closing','_shutdown_procs','_chromium_profile','_chromium_env','_chromium_sandbox','_chromium_sandbox_helper','_userns_disponivel','_chromium_args','_chromium_url','_chromium_scale','_chromium_gpu','_matchbox_bin','_StderrTail'])
patch_window_controls(nura_window,64)
s=object.__new__(UnifiedWindowsShell)
backend=object.__new__(X11Backend)
c=backend.clients=Mock()
backend.x11=Mock()
backend.desktop_win,backend.taskbar_win=11,12
backend.dpy=None
backend.root=720
closing=[]
closing_profiles=[]
backend._ev_buf=(ctypes.c_char*192)()
backend.repaint=True
backend.x11.XPending.return_value=0
sys.modules['nura_input']=NS(TouchEvent=Mock())
frames=[]
def present(*a,**kw):
    frames.append(backend.repaint)
    backend.repaint=False
backend.present=present
s.__dict__.update(theme=None,keyboard=None,_taskbar_touch=lambda e:False,key_focus=None,
     last_frame=10.1,_monitor_at=10,notices=[],dirty=True,bench_timings=None,start_open=False,
     reader=backend,render=lambda:None,fb=backend,surface=None,_last_present_at=None,frames=0,
     notify=Mock(),update_monitor=Mock(),confirm_dialog=None)
app=ChromiumEmbedApp(shell=s)
w=Window(app,160,60,shell=s)
w.app_key="chromium"
s.windows=[w]
s.focus=w
c.children.return_value={11,12}
c.group_windows.return_value=set()
c.find.side_effect=lambda ids,pid,keyboard=False,**kw: 456 if keyboard else 123
c.place.return_value=True
subprocess=Mock()
kb_bin='mock'
browser, keyboard=Mock(pid=12),Mock(pid=13)
browser.poll.return_value=keyboard.poll.return_value=None
subprocess.Popen.side_effect=[browser,keyboard]
RealPath=Path
Path=Mock()
real_os=os
os=Mock()
os.environ={}
os.read.return_value=b'456\n'
app.on_open()
Path=RealPath
c.children.return_value={11,12,123,456}
assert not app.want_kb and subprocess.Popen.call_count==2
def step(button=None,delta=0.025):
    global now
    now+=delta
    def touch(self):
        if button:
            x,y,width,height=button()
            s.on_touch(NS(x=x+width/2,y=y+height/2,type='tap'))
        else:
            BaseShell._pump_input(s)
    BaseShell._pump_input=touch if button else pump
    s.tick()
pump=BaseShell._pump_input
step()
assert app._last_sync and frames==[True]
frames.clear()
step(w.max_button_rect)
step()
step()
assert w.maximized and app._last_sync[1][2]==1920 and frames==[True,True],frames
frames.clear()
backend.x11.XPending.side_effect=[1,0]
ctypes.c_int.from_buffer(backend._ev_buf).value=12
step()
backend.x11.XPending.side_effect=None
assert frames==[True]
step(w.min_button_rect)
step()
assert w.minimized and s.focus is None and not app._last_sync[2]
s.start_open=True
s.activate_app("chromium")
step()
assert not s.start_open and s.focus is w and app._last_sync[2]
print("PASS maximize, idle, Expose, minimize, activate")
for i in range(20):
    step(w.kb_button_rect)
    c.children.return_value={11,12,123,456}
    step()
    assert app._last_sync[-1] and app._last_sync[1][1]+app._last_sync[1][3]<=676
    c.place.assert_called_with(456,(0,676,1920,340),True)
    step(w.kb_button_rect)
    step()
    c.place.assert_called_with(456,(0,676,1920,340),False)
assert subprocess.Popen.call_count==2 and not subprocess.run.called and not keyboard.terminate.called
print("PASS 20 show/hide cycles, one Matchbox launch, zero subprocess.run")
step(w.kb_button_rect)
c.place.return_value=False
step()
assert app._last_sync is None and app._failures==1
c.place.return_value=True
step(delta=0.2)
assert app._last_sync[-1]
s.confirm_dialog={'title':'test'}
step()
assert not app._last_sync[-1] and not app._last_sync[2]
s.confirm_dialog=None
step()
assert app._last_sync[-1]
print("PASS placement failure and retry, dialog hide/restore")
client=object.__new__(Clients)
client.d=None
client.b=backend
client.x=Mock()
client.bad=set()
for initial,expected in [(720,True),(0,True),(1,True),(456,True),(123,True),(999,None)]:
    values=iter([initial,123])
    client.x.XGetInputFocus.side_effect=lambda d,p,r:setattr(p._obj,'value',next(values))
    client.x.XSetInputFocus.reset_mock()
    assert client.focus(123,456) is expected
    assert client.x.XSetInputFocus.called == (initial in (0,1,456,720))
client.rect=lambda id:(0,0,800,300)
client.prop=lambda id,name:{b'WM_CLASS':b'chromium' if id==1 else b'matchbox-keyboard',
    b'WM_NAME':b'Keyboard',b'_NET_WM_PID':444 if id==2 else 13}.get(name)
assert client.find({1,2,3},13,True)==3
s.close_window(w)
assert keyboard.terminate.called and browser.terminate.called and not s.windows
print("PASS focus recovery, foreign focus preserved, PID and class filtering, scoped shutdown")
print("SHA256",hashlib.sha256(source).hexdigest())

#!/usr/bin/python3
"""NURA OS Candidato L — Desktop NURA Unificado sobre X11 (estilo Windows):
- Roda sobre Xorg 1920x1080 paisagem (Rotate CW + toque evdev SwapAxes/InvertY)
- TODAS as janelas (Chromium 159 + apps nativos NURA) têm:
  * [ — ] Minimizar (volta em 1 toque pelo ícone na barra de tarefas / Desktop)
  * [ □ ] Maximizar / Restaurar
  * [ X ] Fechar
  * Arrastar pela barra de título com toque
  * [ KB ] no Chromium para abrir/fechar o teclado virtual (matchbox-keyboard)
- Preserva 100% dos recursos do Candidato K: Wi-Fi panel + persistência p26,
  relógio SNTP, brilho, % real da bateria (PMI8950), Carregador de tomada 700 mA,
  Menu Iniciar (Reiniciar/Desligar) e leitura real de armazenamento da p48 (/run/nura/lower).
"""
import ctypes
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, "/usr/share/nura/src")
if "/run/nura" not in sys.path:
    sys.path.insert(0, "/run/nura")

DESK_W, DESK_H = 1920, 1080


class XSetWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
        ("obdata", ctypes.c_void_p),
        ("f_create_image", ctypes.c_void_p),
        ("f_destroy_image", ctypes.c_void_p),
        ("f_get_pixel", ctypes.c_void_p),
        ("f_put_pixel", ctypes.c_void_p),
        ("f_sub_image", ctypes.c_void_p),
        ("f_add_pixel", ctypes.c_void_p),
    ]


class Clients:
    """Only manage new, top-level clients on the private NURA X server."""
    def __init__(self, backend):
        self.b = backend
        self.x, self.d = x, d = backend.x11, backend.dpy
        P, U, I, L = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long
        x.XQueryTree.argtypes = [P,U,P,P,P,P]
        x.XFree.argtypes = [P]
        x.XInternAtom.argtypes = [P,ctypes.c_char_p,I]
        x.XInternAtom.restype = U
        x.XGetWindowProperty.argtypes = [P,U,U,L,L,I,U,P,P,P,P,P]
        x.XGetGeometry.argtypes = [P,U,P,P,P,P,P,P,P]
        x.XMoveResizeWindow.argtypes = [P,U,I,I,ctypes.c_uint,ctypes.c_uint]
        x.XUnmapWindow.argtypes = [P,U]
        x.XGetInputFocus.argtypes = [P,P,P]
        x.XSetInputFocus.argtypes = [P,U,I,U]
        x.XSync.argtypes = [P,I]
        x.XSetErrorHandler.argtypes = [P]
        x.XSetErrorHandler.restype = P
        self.bad = set()
        # XErrorEvent.resourceid, LP64. Clients may exit between two requests.
        class Error(ctypes.Structure):
            _fields_ = [('type', I), ('display', P), ('resource', U), ('serial', U),
                        ('code', ctypes.c_ubyte), ('request', ctypes.c_ubyte)]
        @ctypes.CFUNCTYPE(I,P,ctypes.POINTER(Error))
        def on_error(display, ptr):
            ev = ptr.contents
            self.bad.add(ev.resource)
            print("L6 XError", ev.code, ev.request, ev.resource, flush=True)
            return 0
        self.handler = on_error
        self.previous = x.XSetErrorHandler(on_error)
        self.atoms = {a:x.XInternAtom(d,a,0) for a in
                      (b'WM_CLASS',b'WM_NAME',b'_NET_WM_PID',b'WM_TRANSIENT_FOR',
                       b'_NET_WM_WINDOW_TYPE',b'_NET_WM_WINDOW_TYPE_NORMAL')}

    def children(self):
        r, p, count = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        ids = ctypes.POINTER(ctypes.c_ulong)()
        if not self.x.XQueryTree(self.d,self.b.root,ctypes.byref(r),ctypes.byref(p),
                                 ctypes.byref(ids),ctypes.byref(count)):
            return set()
        try:
            return set(ids[:count.value]) if count.value else set()
        finally:
            if ids:
                self.x.XFree(ids)

    def prop(self, wid, name):
        data = ctypes.c_void_p()
        kind, count, left = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        fmt = ctypes.c_int()
        rc = self.x.XGetWindowProperty(self.d,wid,self.atoms[name],0,64,0,0,
                *map(ctypes.byref,(kind,fmt,count,left,data)))
        try:
            if not rc and data.value and count.value:
                if fmt.value == 8:
                    return ctypes.string_at(data,count.value)
                if fmt.value == 32:
                    return ctypes.c_ulong.from_address(data.value).value
        finally:
            if data.value:
                self.x.XFree(data)

    def rect(self, wid):
        root = ctypes.c_ulong()
        fields = [ctypes.c_int() for _ in range(6)]
        if self.x.XGetGeometry(self.d,wid,ctypes.byref(root),*map(ctypes.byref,fields)):
            return tuple(v.value for v in fields[:4])

    def find(self, ids, pid, keyboard=False):
        candidates = []
        for wid in ids:
            cls = self.prop(wid,b'WM_CLASS') or b''
            names = set(cls.lower().split(b'\0')) if isinstance(cls,bytes) else set()
            owner = self.prop(wid,b'_NET_WM_PID')
            if owner and owner != pid:
                continue
            if keyboard:
                if owner == pid and b'keyboard' in names:
                    names.add(b'matchbox-keyboard')
                if not names.intersection({b'matchbox-keyboard',b'matchboxkeyboard',b'matchbox_keyboard'}):
                    if cls or self.prop(wid,b'WM_NAME') not in (b'Keyboard',b'Matchbox Keyboard'):
                        continue
            elif not names.intersection({b'chromium',b'chromium-browser'}):
                continue
            if self.prop(wid,b'WM_TRANSIENT_FOR'):
                continue
            if not keyboard and self.prop(wid,b'_NET_WM_WINDOW_TYPE') not in (
                    None,self.atoms[b'_NET_WM_WINDOW_TYPE_NORMAL']):
                continue
            rect = self.rect(wid)
            if rect and rect[2] >= 200 and rect[3] >= 80:
                candidates.append((bool(owner),rect[2]*rect[3],wid))
        return max(candidates)[2] if candidates else None

    def place(self, wid, rect, visible):
        self.bad.discard(wid)
        if visible:
            self.x.XMoveResizeWindow(self.d,wid,*rect)
            self.x.XMapRaised(self.d,wid)
            self.x.XRaiseWindow(self.d,self.b.taskbar_win)
        else:
            self.x.XUnmapWindow(self.d,wid)
        self.x.XSync(self.d,0)
        return wid not in self.bad and (not visible or self.rect(wid) == rect)

    def focus(self, wid, kb, trace=False):
        current, revert = ctypes.c_ulong(), ctypes.c_int()
        self.x.XGetInputFocus(self.d,ctypes.byref(current),ctypes.byref(revert))
        if trace:
            print("L6 focus", current.value, "browser",wid,"kb",kb,flush=True)
        if current.value in (0,1,kb,self.b.root,self.b.desktop_win,self.b.taskbar_win):
            self.bad.discard(wid)
            self.x.XSetInputFocus(self.d,wid,1,0)
            self.x.XSync(self.d,0)
            self.x.XGetInputFocus(self.d,ctypes.byref(current),ctypes.byref(revert))
            return wid not in self.bad and current.value == wid
        return True if current.value == wid else None  # Preserve dialogs and children.


class X11Backend:
    def __init__(self, bar_h: int = 64):
        self.bar_h = bar_h
        self.desk_h = DESK_H - bar_h
        self.xres = DESK_W
        self.yres = DESK_H
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.libc = ctypes.CDLL("libc.so.6")
        self._bind_x11()
        self.dpy = None
        for _ in range(40):
            self.dpy = self.x11.XOpenDisplay(b":0")
            if self.dpy:
                break
            time.sleep(0.2)
        if not self.dpy:
            raise RuntimeError("Nao foi possivel abrir display X11 :0")

        self.scr = self.x11.XDefaultScreen(self.dpy)
        self.root = self.x11.XRootWindow(self.dpy, self.scr)
        self.visual = self.x11.XDefaultVisual(self.dpy, self.scr)
        self.depth = self.x11.XDefaultDepth(self.dpy, self.scr)

        mask = (1 << 2) | (1 << 3) | (1 << 6) | (1 << 8) | (1 << 13) | (1 << 15)
        attrs = XSetWindowAttributes()
        attrs.override_redirect = 1

        self.desktop_win = self.x11.XCreateSimpleWindow(
            self.dpy, self.root, 0, 0, DESK_W, self.desk_h, 0, 0, 0x0B0F1A
        )
        self.x11.XChangeWindowAttributes(self.dpy, self.desktop_win, 1 << 9, ctypes.byref(attrs))
        self.x11.XSelectInput(self.dpy, self.desktop_win, mask)

        self.taskbar_win = self.x11.XCreateSimpleWindow(
            self.dpy, self.root, 0, self.desk_h, DESK_W, self.bar_h, 0, 0, 0x0B0F1A
        )
        self.x11.XChangeWindowAttributes(self.dpy, self.taskbar_win, 1 << 9, ctypes.byref(attrs))
        self.x11.XSelectInput(self.dpy, self.taskbar_win, mask)

        self.gc_desk = self.x11.XCreateGC(self.dpy, self.desktop_win, 0, None)
        self.gc_bar = self.x11.XCreateGC(self.dpy, self.taskbar_win, 0, None)

        self.x11.XMapRaised(self.dpy, self.desktop_win)
        self.x11.XMapRaised(self.dpy, self.taskbar_win)
        self.x11.XFlush(self.dpy)
        self._ev_buf = (ctypes.c_char * 192)()
        self._last_bar_raise = 0.0
        self._finger_down = False
        self.repaint = True
        self.clients = Clients(self)

    def _bind_x11(self):
        c_vp, c_i, c_ui, c_ul, c_l = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong, ctypes.c_long
        x = self.x11
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XOpenDisplay.restype = c_vp
        x.XDefaultScreen.argtypes = [c_vp]
        x.XDefaultScreen.restype = c_i
        x.XRootWindow.argtypes = [c_vp, c_i]
        x.XRootWindow.restype = c_ul
        x.XDefaultVisual.argtypes = [c_vp, c_i]
        x.XDefaultVisual.restype = c_vp
        x.XDefaultDepth.argtypes = [c_vp, c_i]
        x.XDefaultDepth.restype = c_i
        x.XCreateSimpleWindow.argtypes = [c_vp, c_ul, c_i, c_i, c_ui, c_ui, c_ui, c_ul, c_ul]
        x.XCreateSimpleWindow.restype = c_ul
        x.XChangeWindowAttributes.argtypes = [c_vp, c_ul, c_ul, ctypes.POINTER(XSetWindowAttributes)]
        x.XSelectInput.argtypes = [c_vp, c_ul, c_l]
        x.XCreateGC.argtypes = [c_vp, c_ul, c_ul, c_vp]
        x.XCreateGC.restype = c_vp
        x.XMapRaised.argtypes = [c_vp, c_ul]
        x.XRaiseWindow.argtypes = [c_vp, c_ul]
        x.XCreateImage.argtypes = [c_vp, c_vp, c_ui, c_i, c_i, c_vp, c_ui, c_ui, c_i, c_i]
        x.XCreateImage.restype = ctypes.POINTER(XImage)
        x.XPutImage.argtypes = [c_vp, c_ul, c_vp, ctypes.POINTER(XImage), c_i, c_i, c_i, c_i, c_ui, c_ui]
        x.XPending.argtypes = [c_vp]
        x.XPending.restype = c_i
        x.XNextEvent.argtypes = [c_vp, c_vp]
        x.XFlush.argtypes = [c_vp]

    def present(self, src_surface, rotation=90, timings=None):
        src_surface.flush()
        raw = src_surface.get_data()
        stride = src_surface.get_stride()
        buf_ptr = ctypes.addressof(ctypes.c_char.from_buffer(raw))

        if self.repaint:
            img_d = self.x11.XCreateImage(
                self.dpy, self.visual, self.depth, 2, 0, buf_ptr, DESK_W, self.desk_h, 32, stride
            )
            if img_d:
                self.x11.XPutImage(self.dpy, self.desktop_win, self.gc_desk, img_d, 0, 0, 0, 0, DESK_W, self.desk_h)
                img_d.contents.data = None
                self.libc.free(img_d)
                self.repaint = False

        bar_ptr = buf_ptr + (self.desk_h * stride)
        img_b = self.x11.XCreateImage(
            self.dpy, self.visual, self.depth, 2, 0, bar_ptr, DESK_W, self.bar_h, 32, stride
        )
        if img_b:
            self.x11.XPutImage(self.dpy, self.taskbar_win, self.gc_bar, img_b, 0, 0, 0, 0, DESK_W, self.bar_h)
            img_b.contents.data = None
            self.libc.free(img_b)

        now = time.monotonic()
        if now - self._last_bar_raise > 1.0:
            self.x11.XRaiseWindow(self.dpy, self.taskbar_win)
            self._last_bar_raise = now
        self.x11.XFlush(self.dpy)

    def poll(self):
        from nura_input import TouchEvent
        out = []
        ts = time.time()
        while self.x11.XPending(self.dpy) > 0:
            self.x11.XNextEvent(self.dpy, self._ev_buf)
            ev_type = ctypes.c_int.from_buffer(self._ev_buf, 0).value
            if ev_type == 12:  # Expose
                self.repaint = True
            if ev_type in (4, 5, 6):
                win = ctypes.c_ulong.from_buffer(self._ev_buf, 32).value
                ex = ctypes.c_int.from_buffer(self._ev_buf, 64).value
                ey = ctypes.c_int.from_buffer(self._ev_buf, 68).value
                if win == self.taskbar_win:
                    ey += self.desk_h
                if ev_type == 4:
                    self._finger_down = True
                    out.append(TouchEvent("down", float(ex), float(ey), time=ts))
                elif ev_type == 5:
                    self._finger_down = False
                    out.append(TouchEvent("up", float(ex), float(ey), time=ts))
                elif ev_type == 6 and self._finger_down:
                    out.append(TouchEvent("move", float(ex), float(ey), time=ts))
        return out


def patch_window_controls(nura_window, bar_h: int):
    """Adiciona botões Windows (— Minimizar, □ Maximizar/Restaurar, X Fechar, KB) em TODAS as janelas NURA."""
    W = nura_window.Window
    orig_init = W.__init__
    orig_contains = W.contains
    orig_draw_frame = W._draw_frame
    orig_on_touch = W.on_touch

    def new_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        self.minimized = False
        self.maximized = False
        self._saved_rect = None

    def new_contains(self, x, y):
        if getattr(self, "minimized", False):
            return False
        return orig_contains(self, x, y)

    def max_button_rect(self):
        cx, cy, cw, ch = self.close_button_rect()
        return (cx - cw - 8, cy, cw, ch)

    def min_button_rect(self):
        mx, my, mw, mh = self.max_button_rect()
        return (mx - mw - 8, my, mw, mh)

    def kb_button_rect(self):
        if getattr(self.app, "has_x11_kb", False):
            nx, ny, nw, nh = self.min_button_rect()
            return (nx - 68 - 10, ny, 68, nh)
        return None

    def toggle_maximize(self):
        if self.maximized and self._saved_rect:
            self.x, self.y, self.w, self.h = self._saved_rect
            self.maximized = False
        else:
            self._saved_rect = (self.x, self.y, self.w, self.h)
            self.x, self.y, self.w, self.h = 0, 0, DESK_W, DESK_H - bar_h
            self.maximized = True
        if self.shell:
            self.shell.dirty = True

    def minimize(self):
        self.minimized = True
        if self.shell:
            if self.shell.focus is self:
                vis = [w for w in self.shell.windows if not getattr(w, "minimized", False)]
                self.shell.focus = vis[-1] if vis else None
            self.shell.dirty = True

    def new_draw_frame(self, p):
        orig_draw_frame(self, p)
        if getattr(self.shell, "start_window", None) is self:
            return
        th = p.theme
        cx, cy, cw, ch = self.close_button_rect()
        p.round(cx + 2, cy + 4, cw - 4, ch - 8, 6, (0.75, 0.18, 0.22), 0.90)
        p.text("X", cx + cw / 2, cy + ch / 2 + 7, 19, (1.0, 1.0, 1.0), "bold", align="center")
        mx, my, mw, mh = self.max_button_rect()
        p.round(mx + 2, my + 4, mw - 4, mh - 8, 6, (0.20, 0.28, 0.42), 0.95)
        p.round(mx + 12, my + 12, mw - 24, mh - 24, 2, (1.0, 1.0, 1.0), 1.0, filled=False, width=2.5)
        nx, ny, nw, nh = self.min_button_rect()
        p.round(nx + 2, ny + 4, nw - 4, nh - 8, 6, (0.20, 0.28, 0.42), 0.95)
        p.line(nx + 12, ny + nh / 2 + 4, nx + nw - 12, ny + nh / 2 + 4, (1.0, 1.0, 1.0), 3.0, 1.0)
        kbr = self.kb_button_rect()
        if kbr:
            kx, ky, kw, kh = kbr
            p.round(kx, ky + 4, kw, kh - 8, 6, th.accent, 0.95)
            p.text("KB", kx + kw / 2, ky + kh / 2 + 7, 18, (1.0, 1.0, 1.0), "bold", align="center")

    def new_on_touch(self, ev):
        if getattr(self.shell, "start_window", None) is not self:
            mx, my, mw, mh = self.max_button_rect()
            nx, ny, nw, nh = self.min_button_rect()
            kbr = self.kb_button_rect()
            pad = 6
            on_max = (mx - pad) <= ev.x < (mx + mw + pad) and (my - pad) <= ev.y < (my + mh + pad)
            on_min = (nx - pad) <= ev.x < (nx + nw + pad) and (ny - pad) <= ev.y < (ny + nh + pad)
            on_kb = bool(kbr and (kbr[0] - pad) <= ev.x < (kbr[0] + kbr[2] + pad) and (kbr[1] - pad) <= ev.y < (kbr[1] + kbr[3] + pad))
            if ev.type == "down":
                if on_max:
                    self._btn_pressed = "max"
                    return True
                if on_min:
                    self._btn_pressed = "min"
                    return True
                if on_kb:
                    self._btn_pressed = "kb"
                    return True
            elif ev.type == "tap":
                self._btn_pressed = None
                if on_max:
                    self.toggle_maximize()
                    return True
                if on_min:
                    self.minimize()
                    return True
                if on_kb and hasattr(self.app, "toggle_x11_kb"):
                    self.app.toggle_x11_kb()
                    return True
            elif ev.type == "up":
                bp = getattr(self, "_btn_pressed", None)
                self._btn_pressed = None
                if bp == "max" and on_max:
                    self.toggle_maximize()
                    return True
                if bp == "min" and on_min:
                    self.minimize()
                    return True
                if bp == "kb" and on_kb and hasattr(self.app, "toggle_x11_kb"):
                    self.app.toggle_x11_kb()
                    return True
        res = orig_on_touch(self, ev)
        if res and self.shell and ev.type in ("drag", "move", "down", "up"):
            self.shell.dirty = True
        return res

    W.__init__ = new_init
    W.contains = new_contains
    W.max_button_rect = max_button_rect
    W.min_button_rect = min_button_rect
    W.kb_button_rect = kb_button_rect
    W.toggle_maximize = toggle_maximize
    W.minimize = minimize
    W._draw_frame = new_draw_frame
    W.on_touch = new_on_touch


WAKE_CANDIDATES = (
    "/usr/share/nura/desktop/wake/wake.py",
    "/run/nura/desktop/wake/wake.py",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "wake", "wake.py"),
)


def find_wake_script(candidates=WAKE_CANDIDATES):
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def start_wake_supervisor(script=None, popen=None, environ=None):
    """Lanca e supervisiona o wake.py junto com o desktop.

    Antes nada lancava o wake.py (sem servico, sem hook): o blank de
    10 min vinha do DPMS padrao e nao acordava. Agora o desktop sobe
    o processo e o reinicia se ele cair, com backoff. NURA_WAKE=off
    desliga. Retorna a thread supervisora ou None.
    """
    import threading
    environ = os.environ if environ is None else environ
    if environ.get("NURA_WAKE", "").lower() in ("off", "0", "no"):
        print("nura-wake: desligado por NURA_WAKE", flush=True)
        return None
    script = script or find_wake_script()
    if not script:
        print("nura-wake: wake.py nao encontrado; blank sem wake", flush=True)
        return None
    popen = popen or subprocess.Popen

    def supervise():
        delay = 1.0
        while True:
            try:
                proc = popen([sys.executable, script],
                             stdout=subprocess.DEVNULL)
            except OSError as exc:
                print("nura-wake: nao subiu: %s" % exc, flush=True)
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            print("nura-wake: iniciado pid=%s" % proc.pid, flush=True)
            rc = proc.wait()
            print("nura-wake: saiu rc=%s; reiniciando em %.0fs" % (rc, delay),
                  flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 30.0)

    thread = threading.Thread(target=supervise, name="nura-wake",
                              daemon=True)
    thread.start()
    return thread


def _install_nura_hooks(nura_shell):
    # 1. Control Center Wi-Fi status
    try:
        import nura_controlcenter as control_center
        def wifi_status_for_control():
            try:
                with open("/run/nura/wifi-status.txt", encoding="ascii") as stream:
                    msg = stream.read(80).strip()
                if msg and msg.isprintable():
                    return msg
            except (OSError, ValueError):
                pass
            return "Wi-Fi: sem status do perfil"

        class WifiDiagnosticControl(control_center.ControlCenterApp):
            def draw(self, painter):
                for card in self.deck.controls:
                    if card.name == "Wi-Fi" and not card.error:
                        card.detail = card.reason = wifi_status_for_control()
                        break
                return super().draw(painter)

        control_center.ControlCenterApp = WifiDiagnosticControl
    except Exception as exc:
        print("NURA-X11: control center wifi hook:", exc, flush=True)

    # 2. Wi-Fi panel app
    if Path("/run/nura/wifi-enable").is_file():
        try:
            from nura_wifi_panel import install_wifi_panel
            install_wifi_panel(nura_shell)
        except Exception as exc:
            print("NURA-X11: wifi panel hook:", exc, flush=True)

    # 3. Start Menu power broker (Reiniciar / Desligar)
    try:
        import nura_start
        def _broker_run_command(self, cmd):
            if cmd not in ("reboot", "poweroff"):
                self._notify("Acao de energia invalida")
                return False

            def work():
                # socket com timeout de 4 s: fora da thread de UI
                # (A13), via _start_power_async do StartApp
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(4.0)
                    s.connect("/run/nura/power.sock")
                    s.sendall((cmd + "\n").encode("ascii"))
                    rep = s.recv(128).decode("ascii", "replace").strip()
                    s.close()
                except OSError as exc:
                    return "Falha energia: %s" % exc
                if not rep.startswith("OK "):
                    return "Energia recusada: %s" % rep[:120]
                return ("Reinicio solicitado" if cmd == "reboot"
                        else "Desligamento solicitado")

            start = getattr(self, "_start_power_async", None)
            if callable(start):
                return start(work)
            msg = work()
            self._notify(msg)
            return msg.endswith("solicitado")
        nura_start.StartApp._run_command = _broker_run_command
    except Exception as exc:
        print("NURA-X11: power broker hook:", exc, flush=True)

    # 4. Wall charger manual 700 mA hook
    try:
        import nura_charge
        _orig_session = nura_charge.session
        def _broker_wall_session(helper="/run/nura/wall_runner.sh", path="/run/nura-wall/state", now=None):
            return _orig_session(helper=helper, path=path, now=now)
        def _broker_wall_request(action):
            if action not in ("tomada", "desligar"):
                return "Acao de carga invalida"
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(4.0)
                s.connect("/run/nura/power.sock")
                s.sendall(("wall_" + action + "\n").encode("ascii"))
                rep = s.recv(128).decode("ascii", "replace").strip()
                s.close()
            except OSError as exc:
                return "Falha ao solicitar carga: %s" % exc
            if not rep.startswith("OK "):
                return "Carga recusada: %s" % rep[:120]
            return None
        nura_charge.HELPER = "/run/nura/wall_runner.sh"
        nura_charge.session = _broker_wall_session
        nura_charge.request = _broker_wall_request
    except Exception as exc:
        print("NURA-X11: wall charge hook:", exc, flush=True)


# --- Lancamento do Chromium/Matchbox (A1/M1/M2 da auditoria) -----------
# Perfil descartavel e privado, ambiente por allowlist e sandbox so
# quando ha evidencia de que ele sobe (helper setuid ou user
# namespaces): remover --no-sandbox as cegas poderia deixar o
# navegador sem abrir no aparelho. NURA_CHROMIUM_SANDBOX=on|off forca
# a decisao para validar no hardware; o padrao e "auto".

_CHROMIUM_ENV_ALLOW = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
                       "XAUTHORITY", "FONTCONFIG_PATH")


def _chromium_profile(environ):
    """Cria perfil descartavel 0700 (mkdtemp), preferindo o runtime dir."""
    base = environ.get("XDG_RUNTIME_DIR") or ""
    if base and os.path.isdir(base) and not os.path.islink(base):
        try:
            st = os.stat(base)
            if st.st_uid == os.getuid() \
                    and stat.S_IMODE(st.st_mode) & 0o077 == 0:
                return tempfile.mkdtemp(prefix="nura-chromium-", dir=base)
        except OSError:
            pass
    return tempfile.mkdtemp(prefix="nura-chromium-")


def _chromium_env(environ, profile):
    """Ambiente minimo: nada de LD_*/PYTHON*/SSH/DBUS/WAYLAND herdados."""
    env = {k: environ[k] for k in _CHROMIUM_ENV_ALLOW if environ.get(k)}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["DISPLAY"] = ":0"
    env["HOME"] = profile
    runtime = environ.get("XDG_RUNTIME_DIR") or ""
    if runtime and os.path.isdir(runtime) and not os.path.islink(runtime):
        env["XDG_RUNTIME_DIR"] = runtime
    return env


def _chromium_sandbox(environ, euid=None, helper=None, userns=None):
    """True se o Chromium deve subir COM sandbox (sem --no-sandbox)."""
    modo = (environ.get("NURA_CHROMIUM_SANDBOX") or "auto").strip().lower()
    if modo == "off":
        return False
    if euid is None:
        euid = os.getuid()
    if euid == 0:
        return False            # sandbox nao sobe como root
    if modo == "on":
        return True
    if helper is None:
        helper = _chromium_sandbox_helper()
    if helper:
        return True
    if userns is None:
        userns = _userns_disponivel()
    return bool(userns)


def _chromium_sandbox_helper():
    for caminho in ("/usr/lib/chromium/chrome-sandbox",
                    "/usr/lib/chromium-browser/chrome-sandbox",
                    "/opt/google/chrome/chrome-sandbox"):
        try:
            st = os.stat(caminho)
        except OSError:
            continue
        if st.st_uid == 0 and st.st_mode & stat.S_ISUID:
            return caminho
    return None


def _userns_disponivel():
    try:
        with open("/proc/sys/kernel/unprivileged_userns_clone") as fh:
            if fh.read().strip() == "0":
                return False
    except OSError:
        pass
    try:
        with open("/proc/sys/user/max_user_namespaces") as fh:
            return int(fh.read().strip()) > 0
    except (OSError, ValueError):
        return False


def _chromium_args(profile, rect, sandbox):
    cx, cy, cw, ch = rect
    args = ["/usr/bin/chromium"]
    if not sandbox:
        args.append("--no-sandbox")
    args += [
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--disable-background-networking",
        "--force-device-scale-factor=1.5",
        "--user-data-dir=" + profile,
        f"--window-position={cx},{cy}",
        f"--window-size={int(cw / 1.5)},{int(ch / 1.5)}",
        "https://www.google.com/",
    ]
    return args


def main():
    # Corrige leitura de armazenamento: redireciona '/' (overlay 256MB) para p48 real (/run/nura/lower)
    _orig_disk_usage = shutil.disk_usage
    def _real_disk_usage(path):
        if str(path) in ("/", "/home", "/storage") and os.path.ismount("/run/nura/lower"):
            return _orig_disk_usage("/run/nura/lower")
        return _orig_disk_usage(path)
    shutil.disk_usage = _real_disk_usage

    import nura_shell
    import nura_theme as T
    import nura_window

    _install_nura_hooks(nura_shell)

    bar_h = int(getattr(T.Theme("neon", 1.0), "taskbar_h", 64))
    patch_window_controls(nura_window, bar_h)
    backend = X11Backend(bar_h=bar_h)

    kb_bin = shutil.which("matchbox-keyboard")

    closing = []
    closing_profiles = []   # (proc, perfil) aguardando o processo morrer

    class ChromiumEmbedApp(nura_window.App):
        title = "Chromium"
        icon = "globe"
        width = 1600
        height = 880
        min_width = 760
        min_height = 480
        resizable = True
        has_x11_kb = True

        def on_open(self):
            self.before = backend.clients.children()
            self.proc = None
            self.kb_proc = None
            self.kb_wid = None
            self.kb_before = set()
            self.want_kb = False
            self.wid = None
            self._next_focus = 0
            self.kb_requested = None
            self._retry = 0
            self._failures = 0
            self._last_sync = None
            self._failed_state = None
            self._last_find = 0.0
            self.opened = time.monotonic()
            if self.window:
                self.window.x = 160
                self.window.y = 60
                self.window.w = 1600
                self.window.h = 880
            self._profile = _chromium_profile(os.environ)
            env = _chromium_env(os.environ, self._profile)
            self._env = env
            sandbox = _chromium_sandbox(os.environ)
            print("NURA Chromium sandbox:", "ligado" if sandbox else
                  "DESLIGADO (--no-sandbox; sem helper/userns comprovados,"
                  " validar no aparelho ou NURA_CHROMIUM_SANDBOX=on)",
                  flush=True)
            rect = self.window.content_rect() if self.window else (160, 110, 1600, 830)
            self.proc = subprocess.Popen(
                _chromium_args(self._profile, rect, sandbox),
                env=env,
            )

            self.embedded = True
            if kb_bin:
                self._prepare_keyboard()

        def _prepare_keyboard(self):
            self.kb_before = backend.clients.children()
            self.kb_wid = None
            self.kb_start = time.monotonic()
            self._last_find = 0
            self._xid_bytes = b""
            args = [kb_bin] + (["-xid"] if self.embedded else []) + ["-o", "landscape"]
            try:
                self.kb_proc = subprocess.Popen(args, env=self._env,
                    stdout=subprocess.PIPE if self.embedded else subprocess.DEVNULL)
                if self.embedded:
                    os.set_blocking(self.kb_proc.stdout.fileno(),False)
            except OSError:
                self._keyboard_failed()

        def _keyboard_failed(self):
            wanted = self.want_kb
            self._stop_keyboard()
            if self.embedded:
                self.embedded = False
                if wanted:
                    self.want_kb = True
                    self._prepare_keyboard()
            elif wanted:
                self.shell.notify("Falha ao abrir teclado", "err")

        def _keyboard_id(self,ids):
            if not self.embedded:
                return backend.clients.find(ids-self.kb_before,self.kb_proc.pid,True)
            if b"\n" not in self._xid_bytes:
                try:
                    self._xid_bytes += os.read(self.kb_proc.stdout.fileno(),64)
                except BlockingIOError:
                    return None
            line,sep,_ = self._xid_bytes.partition(b"\n")
            if sep and line.isdigit() and len(line)<=10:
                xid=int(line)
                if xid in ids and xid not in self.kb_before:
                    return xid
            return None

        def toggle_x11_kb(self):
            if not kb_bin:
                self.shell.notify("Matchbox indisponível", "warn")
                return
            self.want_kb = not self.want_kb
            self.kb_requested = None
            self._last_sync = None
            self._retry = self._failures = self._last_find = 0
            if self.want_kb:
                self.kb_requested = time.monotonic()
                if self.kb_proc is None or self.kb_proc.poll() is not None:
                    self._prepare_keyboard()
            self.shell.dirty = True

        def _should_be_visible(self):
            return (not self.shell.start_open and not self.window.minimized and
                    not getattr(self.shell, "confirm_dialog", None) and
                    not getattr(self.shell.keyboard, "visible", False) and
                    next((w for w in reversed(self.shell.windows) if not w.minimized), None)
                    is self.window)

        def _stop_keyboard(self):
            if self.kb_proc and self.kb_proc.poll() is None:
                try:
                    closing.append(self.kb_proc)
                    self.kb_proc.terminate()
                except ProcessLookupError:
                    pass
            self.kb_proc = self.kb_wid = None
            self.want_kb = False
            self._last_sync = None

        def on_tick(self, dt):
            if self.proc is None or self.proc.poll() is not None:
                self.shell.close_window(self.window)
                return True
            now = time.monotonic()
            c = backend.clients
            if self.kb_proc and self.kb_proc.poll() is not None:
                self._keyboard_failed()
            if now >= self._last_find:
                ids = c.children()
                if self.wid not in ids:
                    self.wid = c.find(ids - self.before, self.proc.pid)
                    self._last_sync = None
                if self.kb_proc and self.kb_wid not in ids:
                    self.kb_wid = self._keyboard_id(ids)
                    if self.kb_wid:
                        print("L62 KB ready ms",round((now-self.kb_start)*1000),self.embedded,flush=True)
                    elif now - self.kb_start > 8:
                        self._keyboard_failed()
                waiting = not self.wid or (self.kb_proc and not self.kb_wid)
                self._last_find = now + (0.10 if waiting else 1.5)
            if not self.wid:
                if now - self.opened > 15:
                    self.shell.notify("Janela Chromium não identificada", "warn")
                    self.shell.close_window(self.window)
                    return True
                return False
            self.opened = now
            visible = self._should_be_visible()
            show = bool(visible and self.want_kb and self.kb_wid)
            top = DESK_H - bar_h - 340
            if show:
                self.window.y = min(self.window.y, top - self.window.titlebar_h - 160)
            x,y,w,h = self.window.content_rect()
            if show:
                h = min(h,top-y)
            rect = (int(x),int(y),int(w),int(h))
            state = (self.wid,rect,visible,self.kb_wid,show)
            if state != self._last_sync:
                if self._failed_state != state:
                    self._retry = self._failures = 0
                    self._failed_state = state
                if now < self._retry:
                    return False
                ok = c.place(self.wid,rect,visible)
                if self.kb_wid:
                    kb_ok = c.place(self.kb_wid,(0,top,DESK_W,340),show)
                    if not kb_ok and self.embedded and self._failures >= 2:
                        self._keyboard_failed()
                        return True
                    ok = kb_ok and ok
                if not ok:
                    self._failures += 1
                    self._last_find = 0
                    self._retry = now + min(1.0,0.1*self._failures)
                    if self._failures == 3:
                        self.shell.notify("X11 não confirmou a posição da janela", "warn")
                    if self._failures >= 5:
                        self._retry = now + 5
                    return True
                self._failed_state = None
                self._last_sync = state
                self._retry = self._failures = 0
                if visible:
                    c.focus(self.wid,self.kb_wid,True)
                    self._next_focus = now + 0.15
                    if show and self.kb_requested is not None:
                        print("L6 KB requested-to-map ms",round((time.monotonic()-self.kb_requested)*1000),flush=True)
                        self.kb_requested = None
                return True
            if visible and now >= self._next_focus:
                c.focus(self.wid,self.kb_wid)
                self._next_focus = now + (0.20 if show else 1.0)
            return False

        def draw(self, p):
            x, y, w, h = self.window.content_rect()
            p.rect(x, y, w, h, p.theme.bg, 1.0)
            p.text("Chromium 159 carregando...", x + w / 2, y + h / 2, 24, p.theme.dim, "bold", align="center")

        def on_close(self):
            self._stop_keyboard()
            if self.wid:
                backend.clients.place(self.wid,None,False)
            if self.proc and self.proc.poll() is None:
                try:
                    closing.append(self.proc)
                    self.proc.terminate()
                except ProcessLookupError:
                    pass
            # perfil descartavel: apaga quando o processo morrer
            perfil = getattr(self, "_profile", None)
            if perfil:
                if self.proc is None or self.proc.poll() is not None:
                    shutil.rmtree(perfil, ignore_errors=True)
                else:
                    closing_profiles.append((self.proc, perfil))
                self._profile = None
            backend.repaint = True

    BaseShell = nura_shell.NuraShell

    class UnifiedWindowsShell(BaseShell):
        def __init__(self, *args, **kwargs):
            kwargs["fb"] = backend
            kwargs["input_device"] = "/dev/null"
            super().__init__(*args, **kwargs)
            self.reader = backend
            if not any(k == "chromium" for _, k in self.desktop_icons):
                self.desktop_icons.insert(0, ("Chromium", "chromium"))
            if "chromium" not in self.pinned:
                self.pinned.insert(0, "chromium")

        def focus_window(self, win):
            if not getattr(win, "minimized", False):
                super().focus_window(win)
            elif self.focus is win:
                self.focus = next((w for w in reversed(self.windows) if not w.minimized), None)
            self.dirty = True

        def _pump_input(self):
            if closing:
                closing[:] = [p for p in closing if p.poll() is None]
            if closing_profiles:
                vivos = []
                for proc, perfil in closing_profiles:
                    if proc.poll() is None:
                        vivos.append((proc, perfil))
                    else:
                        shutil.rmtree(perfil, ignore_errors=True)
                closing_profiles[:] = vivos
            super()._pump_input()
            if backend.repaint:
                self.dirty = True
            # Changes made during input must be visible in this frame.
            if self.dirty:
                backend.repaint = True

        def pinned_icon(self, key):
            if key == "chromium":
                return "globe"
            if key == "wifi-local":
                return "wifi"
            return super().pinned_icon(key)

        def make_app(self, key):
            if key == "chromium":
                return ChromiumEmbedApp(shell=self)
            return super().make_app(key)

        def close_window(self, win):
            super().close_window(win)
            if getattr(self.focus, "minimized", False):
                self.focus = next((w for w in reversed(self.windows) if not w.minimized), None)

        def activate_app(self, key):
            self.start_open = False
            for win in reversed(self.windows):
                if win.app_key == key:
                    win.minimized = False
                    self.focus_window(win)
                    self.dirty = True
                    return win
            return self.open_app(key)

        def open_app(self, app, **kw):
            if isinstance(app, str):
                for w in list(self.windows):
                    if w.app_key == app:
                        w.minimized = False
                        self.focus_window(w)
                        self.dirty = True
                        return w
            win = super().open_app(app, **kw)
            if win is not None:
                win.minimized = False
            return win

        def draw_windows(self, p):
            for win in self.windows:
                if not getattr(win, "minimized", False):
                    win.draw(p)

    sh = UnifiedWindowsShell(theme="neon")
    start_wake_supervisor()
    print(f"NURA_X11_CANDL62_READY bar_h={bar_h} fps=45", flush=True)
    try:
        sh.run(fps=45)
    finally:
        backend.x11.XSetErrorHandler(backend.clients.previous)


if __name__ == "__main__":
    main()
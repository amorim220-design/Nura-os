#!/usr/bin/python3
"""NurArm OS Candidato L — Desktop NURA Unificado sobre X11 (estilo Windows):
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
import importlib.util
import os
import signal
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

# M3: /run/nura NAO entra no sys.path. Ele e gravavel em runtime e um
# nura_*.py plantado la sombrearia /usr/share/nura/src (injecao de
# modulo no desktop). O unico modulo vindo de la, o painel Wi-Fi, e
# carregado por caminho explicito com validacao de dono/modo
# (_load_wifi_panel). Remove tambem entradas herdadas do ambiente.
sys.path[:] = [p for p in sys.path if p != "/run/nura"]
sys.path.insert(0, "/usr/share/nura/src")


def _load_wifi_panel(path="/run/nura/nura_wifi_panel.py",
                     owners=None):
    """Carrega o painel Wi-Fi de /run/nura sem poluir o sys.path.

    So aceita arquivo regular (sem symlink), dono root ou o proprio
    usuario e sem escrita para grupo/outros. Qualquer desvio: None e
    o desktop sobe sem o painel (nunca executa codigo nao validado).
    """
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        print("NURA-X11: wifi panel recusado (nao e arquivo regular)",
              flush=True)
        return None
    if owners is None:
        owners = (0, os.getuid())
    dono_ok = st.st_uid in owners
    if not dono_ok or st.st_mode & 0o022:
        print("NURA-X11: wifi panel recusado (dono/modo inseguros)",
              flush=True)
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "nura_wifi_panel", path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as exc:
        print("NURA-X11: wifi panel hook:", exc, flush=True)
        return None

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


class XVisual(ctypes.Structure):
    """Visual do Xlib (LP64): so as mascaras interessam (B3)."""
    _fields_ = [
        ("ext_data", ctypes.c_void_p),
        ("visualid", ctypes.c_ulong),
        ("class_", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
        ("bits_per_rgb", ctypes.c_int),
        ("map_entries", ctypes.c_int),
    ]


class Clients:
    """Only manage new, top-level clients on the private NURA X server."""

    # B2: tetos do handler de erros X. Sem teto, um cliente que morre
    # em laco faz o conjunto `bad` e o log crescerem sem limite.
    MAX_BAD = 128
    MAX_ERROR_LOG = 32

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
        x.XMapRaised.argtypes = [P,U]
        x.XGetInputFocus.argtypes = [P,P,P]
        x.XSetInputFocus.argtypes = [P,U,I,U]
        x.XSync.argtypes = [P,I]
        x.XSetErrorHandler.argtypes = [P]
        x.XSetErrorHandler.restype = P
        self.bad = set()
        self._x_errors = 0
        # XErrorEvent.resourceid, LP64. Clients may exit between two requests.
        class Error(ctypes.Structure):
            _fields_ = [('type', I), ('display', P), ('resource', U), ('serial', U),
                        ('code', ctypes.c_ubyte), ('request', ctypes.c_ubyte)]
        @ctypes.CFUNCTYPE(I,P,ctypes.POINTER(Error))
        def on_error(display, ptr):
            ev = ptr.contents
            self._note_x_error(ev.resource, ev.code, ev.request)
            return 0
        self.handler = on_error
        self.previous = x.XSetErrorHandler(on_error)
        self.atoms = {a:x.XInternAtom(d,a,0) for a in
                      (b'WM_CLASS',b'WM_NAME',b'_NET_WM_PID',b'WM_TRANSIENT_FOR',
                       b'_NET_WM_WINDOW_TYPE',b'_NET_WM_WINDOW_TYPE_NORMAL')}

    def _note_x_error(self, resource, code=0, request=0):
        """Registra erro X com teto (B2): `bad` despeja entradas antigas
        (a confirmacao por geometria em place() cobre o despejo) e o
        log para apos MAX_ERROR_LOG, com um aviso de supressao."""
        if resource not in self.bad:
            while len(self.bad) >= self.MAX_BAD:
                self.bad.pop()
            self.bad.add(resource)
        self._x_errors = getattr(self, "_x_errors", 0) + 1
        if self._x_errors <= self.MAX_ERROR_LOG:
            print("L6 XError", code, request, resource, flush=True)
        elif self._x_errors == self.MAX_ERROR_LOG + 1:
            print("L6 XError: log suprimido apos %d erros"
                  % self.MAX_ERROR_LOG, flush=True)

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

    def find(self, ids, pid, keyboard=False, allow_unowned=False):
        """Adota janela nova do processo lancado (B2).

        _NET_WM_PID manda: janela de outro PID nunca e adotada e a do
        PID certo vence qualquer outra. Janela SEM PID (so WM_CLASS)
        so e aceita com allow_unowned=True, que o chamador limita a
        janela curta pos-lancamento -- fora dela, outro cliente local
        com WM_CLASS=chromium nao e focado/ocultado por nos.

        Com navegador e jogo abertos ao mesmo tempo (cada um com
        perfil/processo proprio), e o PID -- nao a classe -- que
        separa as janelas: a de --app=<url> pode ter instancia
        WM_CLASS derivada do host, mas a classe segue chromium.
        """
        candidates = []
        for wid in ids:
            cls = self.prop(wid,b'WM_CLASS') or b''
            names = set(cls.lower().split(b'\0')) if isinstance(cls,bytes) else set()
            owner = self.prop(wid,b'_NET_WM_PID')
            if owner and owner != pid:
                continue
            if not owner and not allow_unowned:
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

    def group_windows(self, ids, pid, main_wid):
        """Janelas top-level do mesmo app (M4): dialogos, popups e o
        seletor de arquivos do Chromium. Pertence ao grupo quem tem o
        mesmo _NET_WM_PID do processo ou e transient da janela
        principal -- sem PID nem transient, nao adota janela alheia."""
        grupo = set()
        for wid in ids:
            if wid == main_wid:
                continue
            owner = self.prop(wid, b'_NET_WM_PID')
            if owner is not None and pid is not None and owner == pid:
                grupo.add(wid)
            elif main_wid and self.prop(wid, b'WM_TRANSIENT_FOR') == main_wid:
                grupo.add(wid)
        return grupo

    def show(self, wid):
        """Remapeia uma janela do grupo ocultada por nos (M4)."""
        self.bad.discard(wid)
        self.x.XMapRaised(self.d, wid)
        self.x.XSync(self.d, 0)
        return wid not in self.bad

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


def _boot_input_grace_s(environ=None):
    """Graca de toque do boot (s), mesma env do shell evdev."""
    environ = os.environ if environ is None else environ
    try:
        valor = float(environ.get("NURA_BOOT_INPUT_GRACE_S", "1.5"))
    except (TypeError, ValueError):
        valor = 1.5
    return max(0.0, min(5.0, valor))


class X11Backend:
    # M6: o shell pode passar retangulos de dano ao present(); sem
    # dano conhecido, apresenta desktop e barra integrais.
    supports_damage = True

    # B3: teto de eventos X drenados por poll() (um flood de motion
    # nao atrasa o quadro; o restante fica para o proximo poll) e
    # formato de pixel esperado da superficie cairo FORMAT_RGB24.
    MAX_EVENTS_PER_POLL = 128
    EXPECTED_MASKS = (0x00FF0000, 0x0000FF00, 0x000000FF)

    @property
    def repaint(self):
        """Compatibilidade: True = redesenho integral pendente."""
        return bool(getattr(self, "_repaint_full", False)
                    or getattr(self, "expose_damage", None))

    @repaint.setter
    def repaint(self, valor):
        self._repaint_full = bool(valor)
        if not valor:
            self.expose_damage = []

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
        # B3: valida uma vez o formato que present() assume (RGB24).
        # Divergencia vira aviso no log, nao tela preta: o fbdev atual
        # e compativel e derrubar o desktop seria pior que cor trocada.
        self._pixel_format_ok = self._check_pixel_format(
            self.depth, self._visual_masks())
        if not self._pixel_format_ok:
            print("NURA-X11: formato de pixel inesperado depth=%s "
                  "mascaras=%s (esperado depth 24/32, RGB24 %s); "
                  "present() segue mesmo assim"
                  % (self.depth, self._visual_masks(),
                     self.EXPECTED_MASKS), flush=True)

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
        # Graca de toque ONDE o toque e lido (CANDW): o desktop
        # real e este processo (x11_desktop via launcher), com
        # touchscreen /dev/null no shell e toque vindo do X11.
        # A graca do NuraShell ancorava no __init__ dele; se a
        # construcao passasse de 1,5 s, evento fantasma enfileirado
        # no X vazava no primeiro poll. Aqui a janela ancora no
        # PRIMEIRO poll (None = ainda nao armada): tudo que ja
        # estava na fila e o que chegar em 1,5 s e descartado.
        self._input_grace_until = None
        self._grace_discarded = 0
        self.expose_damage = []
        self.repaint = True
        self.clients = Clients(self)

    def _visual_masks(self):
        """Mascaras RGB do Visual padrao, ou None se ilegivel."""
        visual = getattr(self, "visual", None)
        # Ponteiro real do Xlib; valores pequenos sao mock/ausencia e
        # ler a estrutura deles seria segfault, nao validacao.
        if not isinstance(visual, int) or visual < 0x10000:
            return None
        try:
            v = XVisual.from_address(visual)
            return (v.red_mask, v.green_mask, v.blue_mask)
        except (ValueError, OSError):
            return None

    @classmethod
    def _check_pixel_format(cls, depth, masks):
        """True se depth/mascaras casam com FORMAT_RGB24 (B3)."""
        if depth not in (24, 32) or masks is None:
            return False
        return tuple(masks) == cls.EXPECTED_MASKS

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

    def _put_region(self, win, gc, ptr, altura, rects, stride):
        """XPutImage so dos retangulos de dano da regiao (M6)."""
        if not rects:
            return
        img = self.x11.XCreateImage(
            self.dpy, self.visual, self.depth, 2, 0, ptr, DESK_W,
            altura, 32, stride)
        if not img:
            return
        for x, y, w, h in rects:
            self.x11.XPutImage(self.dpy, win, gc, img, x, y, x, y, w, h)
        img.contents.data = None
        self.libc.free(img)

    def present(self, src_surface, rotation=90, timings=None,
                damage=None):
        """Apresenta so o dano (M6): desktop e barra separados.

        damage=None: integral (compatibilidade). damage=[]: nada a
        copiar. Lista de (x, y, w, h) em coordenadas da superficie
        1920x1080: cada retangulo e recortado para a janela do
        desktop e/ou da barra -- o relogio de minuto copia ~0,1 MB em
        vez dos ~8,3 MB integrais. Sem MIT-SHM: sem validacao no
        aparelho, o dano ja corta a copia; SHM fica como residuo.
        """
        src_surface.flush()
        raw = src_surface.get_data()
        stride = src_surface.get_stride()
        buf_ptr = ctypes.addressof(ctypes.c_char.from_buffer(raw))

        if damage is None or len(damage) > 32:
            desk_rects = [(0, 0, DESK_W, self.desk_h)]
            bar_rects = [(0, 0, DESK_W, self.bar_h)]
        else:
            desk_rects, bar_rects = [], []
            for x, y, w, h in damage:
                x0, y0 = max(0, int(x)), max(0, int(y))
                x1 = min(DESK_W, int(x) + int(w))
                y1 = min(DESK_H, int(y) + int(h))
                if x1 <= x0 or y1 <= y0:
                    continue
                if y0 < self.desk_h:
                    desk_rects.append(
                        (x0, y0, x1 - x0, min(y1, self.desk_h) - y0))
                if y1 > self.desk_h:
                    by0 = max(y0, self.desk_h)
                    bar_rects.append(
                        (x0, by0 - self.desk_h, x1 - x0, y1 - by0))
        self._put_region(self.desktop_win, self.gc_desk, buf_ptr,
                         self.desk_h, desk_rects, stride)
        self._put_region(self.taskbar_win, self.gc_bar,
                         buf_ptr + self.desk_h * stride, self.bar_h,
                         bar_rects, stride)
        self.repaint = False

        now = time.monotonic()
        if now - self._last_bar_raise > 1.0:
            self.x11.XRaiseWindow(self.dpy, self.taskbar_win)
            self._last_bar_raise = now
        self.x11.XFlush(self.dpy)

    def _grace_active(self):
        """True durante a graca; arma a janela no primeiro poll.

        Backend montado sem __init__ (testes antigos, sem o
        atributo) nao tem graca: pos-boot simulado.
        """
        until = getattr(self, "_input_grace_until", 0.0)
        if until is None:
            until = time.monotonic() + _boot_input_grace_s()
            self._input_grace_until = until
            print("NURA-X11: graca de toque do boot ate +%.1fs; "
                  "eventos enfileirados serao descartados"
                  % _boot_input_grace_s(), flush=True)
        if time.monotonic() < until:
            return True
        if getattr(self, "_grace_discarded", 0):
            print("NURA-X11: %d evento(s) de toque do boot "
                  "descartado(s) na graca"
                  % self._grace_discarded, flush=True)
            self._grace_discarded = 0
        return False

    def poll(self):
        from nura_input import TouchEvent
        out = []
        ts = time.time()
        graca = self._grace_active()
        # B3: teto por quadro; excedente espera o proximo poll (o
        # laco chama de novo ja no quadro seguinte, sem perder down/up
        # -- so o move e coalescido abaixo).
        drenados = 0
        while drenados < self.MAX_EVENTS_PER_POLL \
                and self.x11.XPending(self.dpy) > 0:
            drenados += 1
            self.x11.XNextEvent(self.dpy, self._ev_buf)
            ev_type = ctypes.c_int.from_buffer(self._ev_buf, 0).value
            if ev_type == 12:  # Expose: dano = retangulo exposto
                win = ctypes.c_ulong.from_buffer(self._ev_buf, 32).value
                ex = ctypes.c_int.from_buffer(self._ev_buf, 40).value
                ey = ctypes.c_int.from_buffer(self._ev_buf, 44).value
                ew = ctypes.c_int.from_buffer(self._ev_buf, 48).value
                eh = ctypes.c_int.from_buffer(self._ev_buf, 52).value
                if ew > 0 and eh > 0 and win in (self.desktop_win,
                                                  self.taskbar_win):
                    if win == self.taskbar_win:
                        ey += self.desk_h
                    dano = getattr(self, "expose_damage", None)
                    if dano is None:
                        dano = self.expose_damage = []
                    if len(dano) < 32:
                        dano.append((ex, ey, ew, eh))
                    else:
                        self.repaint = True
                else:
                    self.repaint = True
            if ev_type in (4, 5, 6) and graca:
                # tap fantasma do boot nao vira toque (Jarvis
                # abrindo sozinho); Expose acima continua valendo.
                self._grace_discarded = \
                    getattr(self, "_grace_discarded", 0) + 1
                self._finger_down = False
                continue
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
                    ev = TouchEvent("move", float(ex), float(ey), time=ts)
                    # B3: coalesce moves consecutivos -- so a posicao
                    # mais recente do quadro importa para arrastar.
                    if out and out[-1].type == "move":
                        out[-1] = ev
                    else:
                        out.append(ev)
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


# --- Encerramento de filhos com prazo (M5) ---------------------------
# terminate() sozinho nao basta: um Chromium travado ignorando SIGTERM
# ficava orfao segurando perfil/RAM e colidia com a reabertura. Cada
# filho sobe em sessao propria (start_new_session) e entra em
# `closing` como (proc, prazo); vencido o prazo, kill() no grupo.

def _kill_group(proc, killpg=None):
    try:
        (killpg or os.killpg)(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass


def _terminate_later(proc, closing, grace=3.0, now=None):
    """SIGTERM agora, SIGKILL no grupo se nao morrer em `grace` s."""
    if proc is None or proc.poll() is not None:
        return
    if now is None:
        now = time.monotonic()
    closing.append((proc, now + grace))
    try:
        proc.terminate()
    except (ProcessLookupError, OSError):
        pass


def _reap_closing(closing, now=None, killpg=None):
    """Colhe mortos de `closing` e mata quem passou do prazo."""
    if now is None:
        now = time.monotonic()
    vivos = []
    for entrada in closing:
        proc, prazo = entrada if isinstance(entrada, tuple) \
            else (entrada, None)
        if proc.poll() is not None:
            continue
        if prazo is not None and now >= prazo:
            _kill_group(proc, killpg)
            if proc.poll() is not None:
                continue
        vivos.append((proc, prazo))
    closing[:] = vivos


def _shutdown_procs(procs, grace=3.0, monotonic=None, sleep=None,
                    killpg=None):
    """Limpeza do finally (M5): terminate em todos, espera o prazo,
    kill no grupo dos sobreviventes e colhe (sem travar para sempre)."""
    monotonic = monotonic or time.monotonic
    sleep = sleep or time.sleep
    unicos, vistos = [], set()
    for proc in procs:
        if proc is not None and id(proc) not in vistos:
            vistos.add(id(proc))
            unicos.append(proc)
    for proc in unicos:
        if proc.poll() is None:
            try:
                proc.terminate()
            except (ProcessLookupError, OSError):
                pass
    prazo = monotonic() + grace
    while monotonic() < prazo and \
            any(p.poll() is None for p in unicos):
        sleep(0.05)
    for proc in unicos:
        if proc.poll() is None:
            _kill_group(proc, killpg)
    for proc in unicos:
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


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


XAUTHORITY_PADRAO = "/run/nura/xauthority"
WAKE_HEARTBEAT = "/tmp/nura-wake.heartbeat"


def wake_env(environ=None, exists=os.path.exists):
    """Ambiente do wake (e do xset): DISPLAY + cookie da sessao.

    CANDW 19/12/2026: sem XAUTHORITY o Xorg autenticado recusava o
    xset do wake, o DPMS padrao apagava a tela e o toque evdev
    morria ao reacender. Mesmo caminho de nura-shell/LD36.
    """
    env = dict(os.environ if environ is None else environ)
    env.setdefault("DISPLAY", ":0")
    if not env.get("XAUTHORITY") and exists(XAUTHORITY_PADRAO):
        env["XAUTHORITY"] = XAUTHORITY_PADRAO
    return env


def disable_dpms(environ=None, runner=None, which=shutil.which):
    """Impede o blank do Xorg mesmo sem wake funcional (CANDW).

    O toque do desktop vem do X (input_device=/dev/null): se o DPMS
    apagar e reacender, o Xorg perde o evdev sem hotplug e a sessao
    fica sem toque. Blank e so do NurArm (wake.py). Nunca levanta.
    """
    runner = runner or subprocess.run
    exe = which("xset") or "/usr/bin/xset"
    env = wake_env(environ)
    ok = True
    for args in (["s", "off"], ["-dpms"]):
        try:
            rc = runner([exe] + args, timeout=3, env=env).returncode
        except (OSError, subprocess.SubprocessError) as exc:
            print("nura-desktop: xset %s falhou: %s"
                  % (" ".join(args), exc), flush=True)
            return False
        if rc != 0:
            print("nura-desktop: xset %s retornou %s "
                  "(DISPLAY/XAUTHORITY?)" % (" ".join(args), rc),
                  flush=True)
            ok = False
    if ok:
        print("nura-desktop: DPMS/screensaver do Xorg desligados "
              "(blank so NurArm)", flush=True)
    return ok


def wake_heartbeat_fresh(path=WAKE_HEARTBEAT, now=None, max_age=15.0):
    """True se outra instancia do wake (servico) esta viva."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    return (time.time() if now is None else now) - mtime <= max_age


def start_wake_supervisor(script=None, popen=None, environ=None,
                          registry=None, heartbeat=None):
    """Lanca e supervisiona o wake.py junto com o desktop.

    Antes nada lancava o wake.py (sem servico, sem hook): o blank de
    10 min vinha do DPMS padrao e nao acordava. Agora o desktop sobe
    o processo e o reinicia se ele cair, com backoff. NURA_WAKE=off
    desliga. Retorna a thread supervisora ou None.

    CANDW 19/12/2026: o filho recebe DISPLAY/XAUTHORITY explicitos
    (sem cookie o xset era recusado), o stderr dele NAO vai mais
    para /dev/null (a morte era invisivel) e, se o servico
    nura-wake ja estiver vivo (heartbeat fresco), o supervisor nao
    lanca um segundo wake para disputar capa/brilho.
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
    heartbeat = heartbeat or environ.get("NURA_WAKE_HEARTBEAT") \
        or WAKE_HEARTBEAT
    env = wake_env(environ)

    def supervise():
        delay = 1.0
        while True:
            if wake_heartbeat_fresh(heartbeat):
                # Servico nura-wake vivo: ele e o dono do blank.
                time.sleep(5.0)
                continue
            try:
                proc = popen([sys.executable, script],
                             stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             env=env,
                             start_new_session=True)
                if registry is not None:
                    registry[:] = [proc]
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
        painel = _load_wifi_panel()
        if painel is not None:
            try:
                painel.install_wifi_panel(nura_shell)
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
    # TV + som: PulseAudio isolado do servico nura-tv-audio (null-sink
    # tv). So aponta se o socket existe de verdade; sem servico, o
    # Chromium fica sem PULSE_SERVER como antes.
    pulse_socket = "/run/nura/tv-audio/app/client/socket"
    try:
        import stat as _stat
        if _stat.S_ISSOCK(os.stat(pulse_socket).st_mode):
            env["PULSE_SERVER"] = "unix:" + pulse_socket
    except (OSError, TypeError, ValueError):
        pass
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


def _chromium_scale(environ):
    """Escala do Chromium (B1): padrao 1,5; NURA_CHROMIUM_SCALE
    permite o A/B 1,25x1,5 no aparelho sem editar codigo. Valor fora
    de 1,0-2,0 (ou ilegivel/NaN/inf) volta ao padrao."""
    try:
        escala = float(environ.get("NURA_CHROMIUM_SCALE") or 1.5)
    except (TypeError, ValueError):
        return 1.5
    return escala if 1.0 <= escala <= 2.0 else 1.5


# Etapa A GPU: flags de GPU/WebGL atras de NURA_CHROMIUM_GPU=on
# (desligado por padrao; sem a chave os args sao os de sempre, com
# --disable-gpu). ANGLE sobre GLES via EGL e o caminho do Freedreno
# (Adreno 510, GLES 3.1); sem backend explicito o Chromium pode cair
# para GL desktop/Vulkan/SwiftShader e o WebGL fica preto. A tupla
# repete nura_gpu.CHROMIUM_GPU_FLAGS porque os testes extraem estas
# funcoes por AST; test_low_desktop trava a paridade. Ligar a chave
# nao liga a GPU (isso e DT/candidata, Etapa B/C com OK separado)
# -- so prepara o caminho p/ validar WebGL 2.
_CHROMIUM_GPU_FLAGS = ("--use-gl=angle",
                       "--use-angle=gles-egl",
                       "--enable-gpu-rasterization",
                       "--ignore-gpu-blocklist")


def _chromium_gpu(environ):
    """True so com NURA_CHROMIUM_GPU=on (padrao: software)."""
    valor = (environ.get("NURA_CHROMIUM_GPU") or "").strip().lower()
    return valor in ("on", "1", "true", "yes")


def _chromium_url(url):
    """URL http/https limpa ou ValueError (nada de flag/file:)."""
    url = str(url or "").strip()
    if not url.lower().startswith(("http://", "https://")) \
            or any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("URL de janela Chromium invalida: %r" % url)
    return url


def _chromium_args(profile, rect, sandbox, scale=1.5, gpu=False,
                   url="https://www.google.com/", app=False):
    """Argv do Chromium embutido (navegador ou janela de jogo).

    ``app=True`` vira ``--app=<url>``: sem abas nem barra de
    endereco, a moldura/fechar/minimizar sao da janela NurArm que
    adota o processo. O resto e identico nos dois usos -- perfil
    descartavel proprio (sem singleton reutilizando processo com
    flags velhas, sem estado de GPU gravado de sessao anterior),
    tetos de cache, escala e flags ANGLE/GLES atras da chave GPU.
    """
    cx, cy, cw, ch = rect
    if not (isinstance(scale, (int, float)) and 1.0 <= scale <= 2.0):
        scale = 1.5
    url = _chromium_url(url)
    args = ["/usr/bin/chromium"]
    if not sandbox:
        args.append("--no-sandbox")
    if gpu:
        args += list(_CHROMIUM_GPU_FLAGS)
    else:
        args.append("--disable-gpu")
    args += [
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--disable-background-networking",
        # B1: perfil descartavel em tmpfs/RAM nao pode crescer sem
        # quota; uma janela so nao precisa de varios renderers.
        # Validar no aparelho (abas/popups) antes de apertar mais.
        # Como HOME e o proprio perfil (_chromium_env), o cache de
        # shaders da Mesa tambem nasce/morre com ele: nao entra na
        # poda do overlay (nura-cache-limpeza) e recompila ao
        # reabrir -- preco consciente de nao herdar estado de GPU.
        "--disk-cache-size=33554432",      # 32 MiB
        "--media-cache-size=16777216",     # 16 MiB
        "--renderer-process-limit=1",
        "--force-device-scale-factor=%g" % scale,
        "--user-data-dir=" + profile,
        f"--window-position={cx},{cy}",
        f"--window-size={int(cw / scale)},{int(ch / scale)}",
        "--app=" + url if app else url,
    ]
    return args


def _matchbox_bin(candidates=None):
    """Matchbox por caminho absoluto conhecido (B4), nunca pelo PATH
    herdado: PATH adulterado nao escolhe o binario do teclado."""
    for caminho in candidates or ("/usr/bin/matchbox-keyboard",
                                  "/usr/local/bin/matchbox-keyboard",
                                  "/bin/matchbox-keyboard"):
        if os.path.isabs(caminho) and os.path.isfile(caminho) \
                and os.access(caminho, os.X_OK):
            return caminho
    return None


class _StderrTail:
    """Drena o stderr de um filho guardando so a cauda (B5).

    Sem dreno, stderr em pipe enche e trava o filho; herdado, o log
    do desktop cresce sem limite. A thread guarda os ultimos
    `limit` bytes em memoria e on_close imprime a cauda util.
    """

    def __init__(self, stream, limit=65536):
        self.limit = limit
        self._buf = bytearray()
        self._thread = None
        fd = None
        try:
            fd = stream.fileno() if stream is not None else None
        except (OSError, ValueError):
            fd = None
        if isinstance(fd, int) and fd >= 0:
            import threading
            self._thread = threading.Thread(
                target=self._drain, args=(fd, stream),
                name="nura-stderr-tail", daemon=True)
            self._thread.start()

    def _drain(self, fd, stream):
        try:
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                self._buf += chunk
                if len(self._buf) > self.limit:
                    del self._buf[:len(self._buf) - self.limit]
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def tail(self, max_bytes=2048):
        return bytes(self._buf[-max_bytes:]).decode(
            "utf-8", "replace").strip()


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

    kb_bin = _matchbox_bin()
    # Wrapper nice/ionice do Modo jogo (mesmo do shell.launch): o
    # exec em cadeia preserva o PID, entao Clients.find continua
    # adotando pelo _NET_WM_PID do processo lancado.
    priority_argv = getattr(nura_shell, "_priority_argv", None)

    closing = []
    closing_profiles = []   # (proc, perfil) aguardando o processo morrer

    class ChromiumEmbedApp(nura_window.App):
        """Chromium adotado numa janela NurArm.

        Padrao: navegador comum (Google, janela normal). Jogo web
        (open_web_game) reaproveita a mesma classe com
        url=<port>, app=True (--app, sem abas/barra),
        maximized=True e titulo/icone do jogo -- cada janela com
        perfil descartavel e processo proprios, sem dedup com o
        navegador nem com outro jogo. on_exit (Modo jogo) e
        chamado uma unica vez ao fechar; priority pede o wrapper
        nice/ionice do shell, degradando sem privilegio.
        """
        title = "Chromium"
        icon = "globe"
        width = 1600
        height = 880
        min_width = 760
        min_height = 480
        resizable = True
        has_x11_kb = True

        def __init__(self, shell=None, url="https://www.google.com/",
                     title=None, icon=None, app=False,
                     maximized=False, on_exit=None, priority=False):
            super().__init__(shell=shell)
            self.url = _chromium_url(url)
            if title:
                self.title = str(title)
            if icon:
                self.icon = str(icon)
            self.app_mode = bool(app)
            self.start_maximized = bool(maximized)
            self._on_exit = on_exit
            self.priority = bool(priority)
            self.proc = None
            self._closed = False

        def on_open(self):
            self.before = backend.clients.children()
            self.proc = None
            self.kb_proc = None
            self.kb_wid = None
            self.kb_before = set()
            self.want_kb = False
            self.wid = None
            self.extra_wids = set()      # dialogos/popups (M4)
            self._hidden_extras = set()  # ocultados por nos (M4)
            self._next_focus = 0
            self.kb_requested = None
            self._retry = 0
            self._failures = 0
            self._last_sync = None
            self._failed_state = None
            self._last_find = 0.0
            self.opened = time.monotonic()
            self._launched_at = self.opened   # janela de adocao (B2)
            self._stderr_tail = None
            self._closed = False
            if self.window:
                self.window.x = 160
                self.window.y = 60
                self.window.w = 1600
                self.window.h = 880
                if getattr(self, "start_maximized", False):
                    # Maximiza pela janela NurArm (controles do
                    # shell continuam: fechar/minimizar/restaurar),
                    # nao por --start-fullscreen do Chromium, que
                    # brigaria com o place() da adocao X11. O
                    # retangulo salvo p/ restaurar e o padrao acima.
                    toggle = getattr(self.window, "toggle_maximize",
                                     None)
                    if callable(toggle):
                        toggle()
                    else:
                        self.window.x, self.window.y = 0, 0
                        self.window.w = DESK_W
                        self.window.h = DESK_H - bar_h
                        self.window.maximized = True
            self._profile = _chromium_profile(os.environ)
            env = _chromium_env(os.environ, self._profile)
            self._env = env
            sandbox = _chromium_sandbox(os.environ)
            gpu = _chromium_gpu(os.environ)
            print("NURA Chromium GPU:", "flags de GPU (chave "
                  "NURA_CHROMIUM_GPU=on; validar chrome://gpu)" if gpu
                  else "software (--disable-gpu; padrao)", flush=True)
            print("NURA Chromium sandbox:", "ligado" if sandbox else
                  "DESLIGADO (--no-sandbox; sem helper/userns comprovados,"
                  " validar no aparelho ou NURA_CHROMIUM_SANDBOX=on)",
                  flush=True)
            rect = self.window.content_rect() if self.window else (160, 110, 1600, 830)
            argv = _chromium_args(
                self._profile, rect, sandbox,
                scale=_chromium_scale(os.environ), gpu=gpu,
                url=getattr(self, "url", "https://www.google.com/"),
                app=getattr(self, "app_mode", False))
            if getattr(self, "priority", False):
                # Modo jogo: mesmo wrapper do shell.launch. Sem
                # wrapper (shell antigo), abre sem prioridade em
                # vez de falhar -- prioridade degrada, nunca barra.
                try:
                    wrapper = priority_argv
                except NameError:   # classe extraida em teste
                    wrapper = None
                if callable(wrapper):
                    argv = wrapper(argv)
            # B5: stdin fechado, stdout descartado e stderr drenado
            # com cauda limitada (nada herdado sem teto).
            self.proc = subprocess.Popen(
                argv,
                env=env, start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            self._stderr_tail = _StderrTail(self.proc.stderr)

            self.embedded = True
            if kb_bin:
                self._prepare_keyboard()

        def _prepare_keyboard(self):
            self.kb_before = backend.clients.children()
            self.kb_wid = None
            self.kb_start = time.monotonic()
            self._last_find = 0
            self._xid_bytes = b""
            self._kb_eof = False
            args = [kb_bin] + (["-xid"] if self.embedded else []) + ["-o", "landscape"]
            try:
                self.kb_proc = subprocess.Popen(args, env=self._env,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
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

        def _drain_kb_stdout(self, budget=4096):
            """Drena o pipe do Matchbox com teto por chamada (B4).

            Antes so lia ate o XID: depois disso o pipe enchia e o
            teclado podia travar escrevendo log. So os primeiros bytes
            (o XID) sao guardados; o resto e descartado. EOF marca
            _kb_eof para nao esperar o timeout de 8 s a toa.
            """
            proc = self.kb_proc
            if not self.embedded or proc is None \
                    or getattr(proc, "stdout", None) is None \
                    or getattr(self, "_kb_eof", False):
                return
            # ate 4 leituras: o EOF so aparece na leitura seguinte
            # ao ultimo dado, e o teto total continua `budget`
            total = 0
            for _ in range(4):
                if total >= budget:
                    return
                try:
                    chunk = os.read(proc.stdout.fileno(),
                                    min(1024, budget - total))
                except BlockingIOError:
                    return
                except OSError:
                    self._kb_eof = True
                    return
                if not chunk:
                    self._kb_eof = True
                    return
                total += len(chunk)
                if len(self._xid_bytes) < 128:
                    self._xid_bytes = (self._xid_bytes + chunk)[:128]

        def _keyboard_id(self,ids):
            """XID do teclado, None aguardando, False em EOF sem XID."""
            if not self.embedded:
                # B2: sem _NET_WM_PID so na janela pos-lancamento
                janela = time.monotonic() - getattr(
                    self, "kb_start", 0) <= 8
                return backend.clients.find(
                    ids-self.kb_before, self.kb_proc.pid, True,
                    allow_unowned=janela)
            self._drain_kb_stdout()
            line,sep,_ = self._xid_bytes.partition(b"\n")
            line = line.strip()
            # EOF sem newline tambem vale se o conteudo e o XID (B4)
            if (sep or getattr(self, "_kb_eof", False)) \
                    and line.isdigit() and len(line) <= 10:
                xid = int(line)
                if xid in ids and xid not in self.kb_before:
                    return xid
            if getattr(self, "_kb_eof", False):
                return False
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

        def _sync_extras(self, visible, ids=None):
            """Oculta/mostra dialogos e popups junto (M4).

            Ao ocultar, varre as janelas na hora (um dialogo aberto
            desde a ultima varredura nao fica orfao visivel). Ao
            mostrar, remapeia so o que nos ocultamos e ainda existe.
            """
            c = backend.clients
            if ids is None:
                ids = c.children()
            grupo = c.group_windows(ids, self.proc.pid if self.proc
                                    else None, self.wid)
            if not isinstance(grupo, (set, list, tuple)):
                grupo = set()
            self.extra_wids = set(grupo) - {self.kb_wid}
            ok = True
            if visible:
                for wid in sorted(self._hidden_extras & set(ids)):
                    if c.show(wid):
                        self._hidden_extras.discard(wid)
                    else:
                        ok = False
                self._hidden_extras &= set(ids)
            else:
                for wid in sorted(self.extra_wids):
                    if wid in self._hidden_extras:
                        continue
                    if c.place(wid, None, False):
                        self._hidden_extras.add(wid)
                    else:
                        ok = False
            return ok

        def _stop_keyboard(self):
            proc = self.kb_proc
            _terminate_later(proc, closing)
            if proc is not None and getattr(proc, "stdout", None):
                try:
                    proc.stdout.close()
                except (OSError, ValueError):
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
            elif self.kb_proc and self.kb_wid:
                self._drain_kb_stdout()   # B4: pipe nunca enche
            if now >= self._last_find:
                ids = c.children()
                if self.wid not in ids:
                    # B2: sem _NET_WM_PID so nos 15 s pos-lancamento
                    janela = now - getattr(
                        self, "_launched_at", now) <= 15
                    self.wid = c.find(ids - self.before, self.proc.pid,
                                      allow_unowned=janela)
                    self._last_sync = None
                if self.wid:
                    grupo = c.group_windows(ids, self.proc.pid, self.wid)
                    if isinstance(grupo, (set, list, tuple)):
                        self.extra_wids = set(grupo) - {self.kb_wid}
                if self.kb_proc and self.kb_wid not in ids:
                    achado = self._keyboard_id(ids)
                    self.kb_wid = achado or None
                    if self.kb_wid:
                        print("L62 KB ready ms",round((now-self.kb_start)*1000),self.embedded,flush=True)
                    elif achado is False or now - self.kb_start > 8:
                        # B4: EOF sem XID falha ja, sem esperar 8 s
                        self._keyboard_failed()
                waiting = not self.wid or (self.kb_proc and not self.kb_wid)
                self._last_find = now + (0.10 if waiting else 1.5)
            if not self.wid:
                if now - self.opened > 15:
                    self.shell.notify(
                        "Janela %s não identificada"
                        % getattr(self, "title", "Chromium"), "warn")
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
            state = (self.wid,rect,visible,self.kb_wid,
                     tuple(sorted(getattr(self, 'extra_wids', ()))),show)
            if state != self._last_sync:
                if self._failed_state != state:
                    self._retry = self._failures = 0
                    self._failed_state = state
                if now < self._retry:
                    return False
                ok = c.place(self.wid,rect,visible)
                # M4: dialogos/popups acompanham (varredura fresca
                # ao ocultar, para nenhum ficar visivel orfao)
                if not self._sync_extras(visible):
                    ok = False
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
            p.text("%s carregando..." % getattr(self, "title", "Chromium"),
                   x + w / 2, y + h / 2, 24, p.theme.dim, "bold",
                   align="center")

        def on_close(self):
            if getattr(self, "_closed", False):
                return
            self._closed = True
            tail = getattr(self, "_stderr_tail", None)
            if tail is not None and tail.tail():
                print("NURA Chromium stderr (cauda):", tail.tail(),
                      flush=True)
            self._stderr_tail = None
            self._stop_keyboard()
            if self.wid:
                self._sync_extras(False)
                backend.clients.place(self.wid,None,False)
            _terminate_later(self.proc, closing)
            # perfil descartavel: apaga quando o processo morrer
            perfil = getattr(self, "_profile", None)
            if perfil:
                if self.proc is None or self.proc.poll() is not None:
                    shutil.rmtree(perfil, ignore_errors=True)
                else:
                    closing_profiles.append((self.proc, perfil))
                self._profile = None
            backend.repaint = True
            # Modo jogo: avisa a saida uma unica vez (fechar a
            # janela ou o processo morrer e o on_tick fechar).
            on_exit = getattr(self, "_on_exit", None)
            self._on_exit = None
            if callable(on_exit):
                on_exit()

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
                _reap_closing(closing)
            if closing_profiles:
                vivos = []
                for proc, perfil in closing_profiles:
                    if proc.poll() is None:
                        vivos.append((proc, perfil))
                    else:
                        shutil.rmtree(perfil, ignore_errors=True)
                closing_profiles[:] = vivos
            if super()._pump_input():
                # toque pode mudar qualquer area: dano integral
                self._mark_damage()
            # M6: Expose vira dano por retangulo, nao redesenho total
            for rect in getattr(backend, "expose_damage", None) or []:
                self._mark_damage(rect)
            if getattr(backend, "expose_damage", None):
                backend.expose_damage = []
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

        def open_web_game(self, url, title=None, on_exit=None,
                          priority=False):
            """Janela de jogo web (Game Hub): --app maximizada.

            Sem dedup de proposito: passa a instancia (nao a chave
            "chromium"), entao cada port abre janela/processo/
            perfil descartavel proprios e coexiste com o navegador
            comum e com outro jogo; Clients.find adota pelo PID de
            cada processo. Devolve a janela, ou None se o Chromium
            nem subiu (a janela morta e fechada aqui, sem disparar
            on_exit -- quem chamou trata a falha de lancamento).
            """
            app = ChromiumEmbedApp(
                shell=self, url=url, title=title or "Jogo web",
                icon="gamepad", app=True, maximized=True,
                on_exit=on_exit, priority=priority)
            win = self.open_app(app)
            if win is None or getattr(app, "proc", None) is None:
                app._on_exit = None
                if win is not None:
                    self.close_window(win)
                return None
            return win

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
    wake_procs = []
    # Antes do wake: mesmo se ele nao subir, o DPMS do Xorg nao pode
    # apagar a tela e matar o toque evdev (CANDW).
    disable_dpms()
    start_wake_supervisor(registry=wake_procs)
    print(f"NURA_X11_CANDL62_READY bar_h={bar_h} fps=45", flush=True)
    try:
        # M7: 45 fps interagindo; o laco cai para idle_fps ocioso
        sh.run(fps=45, idle_fps=8)
    finally:
        # M5: nenhum filho orfao (Chromium, teclado, wake, closing)
        filhos = [entrada[0] if isinstance(entrada, tuple) else entrada
                  for entrada in closing]
        filhos += wake_procs
        for win in list(getattr(sh, "windows", [])):
            app = getattr(win, "app", None)
            filhos += [getattr(app, "proc", None),
                       getattr(app, "kb_proc", None)]
        _shutdown_procs(filhos)
        for _proc, perfil in closing_profiles:
            shutil.rmtree(perfil, ignore_errors=True)
        backend.x11.XSetErrorHandler(backend.clients.previous)


if __name__ == "__main__":
    main()
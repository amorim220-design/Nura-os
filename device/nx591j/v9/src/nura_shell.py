#!/usr/bin/env python3
"""NURA OS — NURA Shell (o desktop).

Compositor/DE nativo: desenha em 1920x1080 sobre cairo e apresenta
rotacionado no painel retrato do NX591J (rotacao por software).

Elementos:
  * area de trabalho com icones (coluna esquerda)
  * widgets: relogio+data (canto superior direito) e monitor de
    sistema (CPU / RAM / armazenamento) logo abaixo
  * barra de tarefas: Iniciar, busca, aplicativos fixados, indicadores
    (Bluetooth / Wi-Fi / bateria / volume) e relogio
  * janelas moveis e redimensionaveis (NURA Terminal, Explorer, ...)
  * menu Iniciar (NURA Start)

Sem X11, sem Wayland, sem mesa, sem GPU. Somente cairo + evdev.
"""

import os
import re
import shlex
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cairo  # noqa: E402

import nura_theme as T  # noqa: E402
from nura_fb import Framebuffer  # noqa: E402
from nura_input import GestureDetector, InputReader, TouchEvent  # noqa: E402
from nura_ui import Painter, draw_wallpaper, draw_nura_wordmark  # noqa: E402
from nura_window import App, Window  # noqa: E402

DESK_W, DESK_H = 1920, 1080

def _muse_avatar_path():
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, "..", "assets", "avatar",
                              "muse-avatar.png"),
                 os.path.join(here, "..", "..", "assets", "avatar",
                              "muse-avatar.png"),
                 "/usr/share/nura/assets/avatar/muse-avatar.png"):
        if os.path.isfile(cand) or os.path.isfile(cand + ".b64"):
            return cand
    return os.path.join(here, "..", "..", "assets", "avatar",
                        "muse-avatar.png")


MUSE_AVATAR = _muse_avatar_path()
def _wallpaper_path():
    # NurArm e o padrao; neon-reference e legado. Aceita .png e
    # .png.b64 (asset do repo): sem checar o .b64, a busca caia no
    # caminho inexistente e um PNG antigo instalado vencia (17/12).
    here = os.path.dirname(os.path.abspath(__file__))
    bases = (os.path.join(here, "..", "assets", "wallpaper"),
             os.path.join(here, "..", "..", "assets", "wallpaper"),
             "/usr/share/nura/assets/wallpaper")
    for nome in ("nurarm-wallpaper.png", "neon-reference.png"):
        for base in bases:
            cand = os.path.join(base, nome)
            if os.path.isfile(cand) or os.path.isfile(cand + ".b64"):
                return cand
    return os.path.join(bases[1], "nurarm-wallpaper.png")


NEON_WALLPAPER = _wallpaper_path()
WALLPAPER = NEON_WALLPAPER

# Log proprio /run/nura/shell.log (journal do aparelho nao sobe;
# CANDW 19/12/2026). Tolerante: sem o helper, volta ao print.
try:
    import nura_log
except Exception:
    nura_log = None


def _shell_log(line):
    if nura_log is not None:
        nura_log.write_log("shell", line)
    else:
        print("[nura] %s" % line)


# --- import tolerante: os componentes podem ainda nao existir -------
# Import tolerante logando a causa (M21): nao so ImportError -- um
# modulo que levanta outra excecao ao importar nao pode derrubar o
# shell nem sumir sem registro.
try:
    import nura_sysinfo
except Exception as _e:
    _shell_log("nura_sysinfo indisponivel: %s" % _e)
    nura_sysinfo = None
try:
    import nura_recovery
except Exception as _e:
    _shell_log("nura_recovery indisponivel: %s" % _e)
    nura_recovery = None
try:
    from nura_start import StartApp
except Exception as _e:
    _shell_log("nura_start indisponivel: %s" % _e)
    StartApp = None
try:
    from nura_keyboard import Keyboard
except Exception as _e:
    _shell_log("nura_keyboard indisponivel: %s" % _e)
    Keyboard = None



# --- lancamento de comandos (A11) ------------------------------------
# launch() NAO usa shell: o comando (Exec= de .desktop, catalogo do
# Game Hub, "abrir com" do Explorer) e quebrado com shlex e executado
# como argv. Sintaxe de shell (pipe, redirect, ;, &&, $(...), $VAR)
# e recusada explicitamente em vez de expandida sobre dado de arquivo;
# nenhum comando legitimo dos catalogos atuais depende dela (o
# emulador usa shlex.quote, o Exec ja vem sem codigos de campo). Quem
# precisar de shell de verdade pode pedir "sh -c ..." no proprio Exec.
_FIELD_CODE_RE = re.compile(r"%[fFuUdDnNickvm]")
_SHELL_TOKENS = ("|", "||", "&&", ";", "&", ">", ">>", "<", "<<", "$",
                 "2>", "2>>", "&>", ">&", "<&")
_ENV_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_SHELL_EXPAND_RE = re.compile(r"\$\(|`|\$\{?[A-Za-z_]")


#: Wrapper de prioridade do Modo jogo (Game Hub): tenta nice -5 e
#: ionice best-effort 0 no proprio processo e executa o jogo. Sem
#: privilegio o nice negativo e recusado pelo kernel e o jogo abre
#: mesmo assim, com a prioridade que der -- degradar, nunca falhar
#: por prioridade e nunca pedir sudo. Prioridade e do processo do
#: jogo; ao sair, some com ele (reversivel por construcao).
_GAME_PRIORITY_WRAPPER = (
    "import os, shutil, sys\n"
    "argv = sys.argv[2:]\n"
    "try:\n"
    "    os.nice(-5)\n"
    "except Exception:\n"
    "    pass\n"
    "ionice = shutil.which('ionice')\n"
    "if ionice:\n"
    "    try:\n"
    "        os.execvp(ionice, [ionice, '-c2', '-n0', '--'] + argv)\n"
    "    except OSError:\n"
    "        pass\n"
    "os.execvp(argv[0], argv)\n"
)


def _priority_argv(argv):
    """argv do jogo atras do wrapper de prioridade (sem shell)."""
    return [sys.executable or "python3", "-c",
            _GAME_PRIORITY_WRAPPER, "--"] + list(argv)


def _parse_launch(cmd):
    """Traduz um comando de catalogo em (argv, env_extra).

    Remove codigos de campo do .desktop (%f/%F/%u/%U/%i/%c/%k/...;
    %% vira %), aceita atribuicoes VAR=valor no inicio como ambiente
    e levanta ValueError para vazio, aspas quebradas ou sintaxe de
    shell.
    """
    if isinstance(cmd, (list, tuple)):
        argv = [str(a) for a in cmd]
    else:
        # punctuation_chars separa operadores (; | & > ...) mesmo
        # colados, respeitando aspas: 'a;b' continua argumento literal
        lex = shlex.shlex(str(cmd or ""), posix=True,
                          punctuation_chars=True)
        lex.whitespace_split = True
        argv = list(lex)
    env = {}
    while len(argv) > 1:
        m = _ENV_ASSIGN_RE.match(argv[0])
        if not m:
            break
        env[m.group(1)] = m.group(2)
        argv = argv[1:]
    limpo = []
    for tok in argv:
        if tok in _SHELL_TOKENS or _SHELL_EXPAND_RE.search(tok):
            raise ValueError("sintaxe de shell nao suportada: %s" % tok)
        if _FIELD_CODE_RE.search(tok):
            sem = _FIELD_CODE_RE.sub("", tok)
            if not sem or sem.endswith("="):
                continue
            tok = sem
        limpo.append(tok.replace("%%", "%"))
    if not limpo:
        raise ValueError("comando vazio")
    limpo[0] = os.path.expanduser(limpo[0])
    return limpo, env


class NuraShell(object):
    def __init__(self, fb=None, mock=None, theme="neon", ui_scale=1.0,
                 input_device=None, boot_progress=None):
        self.fb = fb or Framebuffer(mock=mock)
        # O quadro final tem fundo opaco; as camadas ainda usam alpha.
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, DESK_W, DESK_H)
        self.ctx = cairo.Context(self.surface)
        self.theme = T.Theme(theme, ui_scale)
        self.painter = Painter(self.ctx, self.theme)
        self.t0 = time.time()
        # Jarvis abrindo sozinho (17/12/2026): eventos de toque
        # enfileirados antes do desktop aparecer (fantasma/stale do
        # Xorg/evdev) nao podem virar tap no orb/icone. Janela curta
        # de graca drenando a fila; depois o toque e normal.
        try:
            _graca = float(os.environ.get("NURA_BOOT_INPUT_GRACE_S", "1.5"))
        except ValueError:
            _graca = 1.5
        self._input_grace_until = time.monotonic() + max(0.0, min(5.0, _graca))
        self.last_frame = time.time()
        self.bench_timings = None
        self.bench_draw = None
        self.frames = 0
        # recuperacao (C4): sucesso apos o 1o quadro, falha em
        # excecao do laco; ver _note_frame_ok/_note_frame_failure
        self._recovery_module = nura_recovery
        self._recovery_success_recorded = False
        self._frame_failures = 0
        self.fps = 0.0
        self._last_present_at = None
        self.dirty = True
        # M6: dano conhecido do quadro (None = integral/desconhecido)
        self._damage_rects = None
        self._battery_cache = None   # M7: (monotonic, valor)
        if boot_progress is not None:
            boot_progress(self.fb, 1)

        # --- entrada ---
        self.reader = None
        self.gesture = GestureDetector()
        if input_device is None:
            try:
                from nura_input import find_touch_device
                input_device = find_touch_device()
            except Exception as e:
                self._log_once("find_touch_device", e)
                input_device = None
        if input_device and os.path.exists(input_device):
            try:
                self.reader = InputReader(input_device).open()
                self._log("touchscreen: %s" % input_device)
            except Exception as e:
                self._log("falha ao abrir %s: %s" % (input_device, e))

        if boot_progress is not None:
            boot_progress(self.fb, 2)

        # --- apps ---
        self.windows = []
        self.focus = None
        self.start_open = False
        self.start_app = None
        self.start_window = None
        self.sysinfo = None
        if nura_sysinfo is not None:
            try:
                self.sysinfo = nura_sysinfo.SysInfo()
            except Exception as e:
                self._log_once("sysinfo-init", e)
                self.sysinfo = None
        self.filemgr = None
        try:
            import nura_filemgr
            self.filemgr = nura_filemgr.FileManager()
        except Exception as e:
            self._log_once("filemgr-init", e)
            self.filemgr = None

        self._monitor_at = 0.0
        self.monitor = {}
        self.notices = []          # mensagens temporarias
        self._children = []        # Popen de launch() (A11)
        self.pressed = {}          # botoes pressionados
        self.bg_surface = None
        self.bg_cache_key = None
        self.widget_cache = None
        self.widget_cache_key = None

        # --- teclado virtual nativo ---
        self.keyboard = None
        if Keyboard is not None:
            try:
                self.keyboard = Keyboard(shell=self)
            except Exception as e:
                self._log_once("keyboard-init", e)
                self.keyboard = None
        self.key_focus = None      # app que esta receiving keys

        self.desktop_icons = [
            ("Computador", "explorer"),
            ("Pasta Pessoal", "explorer"),
            ("Terminal ARM64", "terminal"),
            ("Navegador Web", "explorer"),
            ("Configurações", "control"),
            ("NurArm AI", "assistant"),
        ]
        self.pinned = ["explorer", "terminal", "assistant", "control",
                       "performance", "games"]
        self.selected_icon = None
        if boot_progress is not None:
            boot_progress(self.fb, 3)

    def _log(self, linha):
        """Log proprio do shell; globals() p/ extracao em teste."""
        helper = globals().get("nura_log")
        if helper is not None:
            helper.write_log("shell", linha)
        else:
            print("[nura] %s" % linha)

    def _log_once(self, origem, exc):
        """Loga uma vez por origem+tipo de erro (M21).

        Os `except Exception: pass` criticos (on_tick a cada quadro,
        inicializacoes, on_close) engoliam a falha sem registro; logar
        toda vez inundaria o log a 20-45 Hz. Uma vez por origem, e de
        novo se a origem voltar a funcionar e falhar outra vez
        (_log_clear). So usa builtins: testes extraem a classe sem o
        modulo inteiro.
        """
        seen = getattr(self, "_logged_once", None)
        if seen is None:
            seen = self._logged_once = set()
        key = (origem, type(exc).__name__)
        if key in seen or len(seen) >= 64:
            return False
        seen.add(key)
        self._log("%s: %s: %s" % (origem, type(exc).__name__, exc))
        return True

    def _log_clear(self, origem):
        seen = getattr(self, "_logged_once", None)
        if seen:
            seen.difference_update(k for k in list(seen) if k[0] == origem)

    # B5: backoff do on_tick que falha. Logar uma vez (M21) nao basta:
    # o app quebrado continuava chamado a 45 Hz, queimando CPU no
    # caminho da excecao. Tres falhas seguidas sao toleradas (falha
    # transitoria se recupera no quadro seguinte); depois o intervalo
    # dobra de 0,5 s ate 5 s. Sucesso zera o estado.
    def _on_tick_state(self):
        estado = getattr(self, "_on_tick_backoff", None)
        if estado is None:
            estado = self._on_tick_backoff = {}
        # poda janelas fechadas: o dict nao cresce sem teto e um id()
        # reutilizado nao herda o backoff de outra janela
        vivos = {id(w) for w in getattr(self, "windows", [])}
        for chave in list(estado):
            if chave not in vivos:
                del estado[chave]
        return estado

    def _on_tick_allowed(self, win, now):
        entrada = self._on_tick_state().get(id(win))
        if not entrada or entrada[0] is not win:
            return True
        return now >= entrada[2]

    def _on_tick_failed(self, win, now):
        estado = self._on_tick_state()
        entrada = estado.get(id(win))
        falhas = entrada[1] + 1 if entrada and entrada[0] is win else 1
        atraso = 0.0 if falhas <= 3 else min(
            5.0, 0.5 * 2 ** min(falhas - 4, 4))
        estado[id(win)] = (win, falhas, now + atraso)
        return atraso

    def _on_tick_ok(self, win):
        self._on_tick_state().pop(id(win), None)

    # ==================================================================
    # API para os aplicativos
    # ==================================================================

    def open_app(self, app, **kw):
        """Abre um aplicativo (instancia de App) em uma janela."""
        key = app if isinstance(app, str) else None
        if key is not None:
            app = self.make_app(app)
            if app is None:
                return None
        win = Window(app, x=180 + 40 * (len(self.windows) % 5),
                     y=90 + 28 * (len(self.windows) % 5), shell=self)
        self.windows.append(win)
        win.app_key = key
        self.focus_window(win)
        try:
            app.on_open()
        except Exception as e:
            self.notify("erro ao abrir %s: %s" % (getattr(app, "title", "app"),
                                                  e), "err")
        self.dirty = True
        return win

    def make_app(self, key):
        """Instancia um app interno pelo identificador."""
        table = {
            "explorer": ("nura_explorer", "ExplorerApp"),
            "terminal": ("nura_terminal", "TerminalApp"),
            "control": ("nura_controlcenter", "ControlCenterApp"),
            "performance": ("nura_performance", "PerformanceApp"),
            "games": ("nura_gamehub", "GameHub"),
            "assistant": ("nura_assistant", "AssistantApp"),
            "start": ("nura_start", "StartApp"),
        }
        if key not in table:
            self.notify("aplicativo desconhecido: %s" % key, "err")
            return None
        mod_name, cls_name = table[key]
        try:
            mod = __import__(mod_name)
            cls = getattr(mod, cls_name)
            return cls(shell=self)
        except Exception as e:
            self.notify("NURA %s indisponivel (%s)" % (key, e), "warn")
            return None

    def close_window(self, win):
        if win in self.windows:
            self.windows.remove(win)
        if self.key_focus is win.app:
            self.set_key_focus(None)
        if self.focus is win:
            self.focus = self.windows[-1] if self.windows else None
            self._notify_focus(win.app, False)
            if self.focus is not None:
                self._notify_focus(self.focus.app, True)
        try:
            win.app.on_close()
        except Exception as e:
            self._log_once("on_close:%s" % getattr(win.app, "title", "app"), e)
        self.dirty = True

    def _notify_focus(self, app, focused):
        """B14: on_focus existia nos apps mas nunca era chamado."""
        try:
            app.on_focus(focused)
        except Exception as e:
            self._log_once("on_focus:%s" % getattr(app, "title", "app"), e)

    def focus_window(self, win):
        if win in self.windows:
            if self.key_focus is not None and self.key_focus is not win.app:
                self.set_key_focus(None)
            anterior = self.focus
            self.windows.remove(win)
            self.windows.append(win)
            self.focus = win
            if anterior is not win:
                if anterior is not None:
                    self._notify_focus(anterior.app, False)
                self._notify_focus(win.app, True)
        self.dirty = True

    def notify(self, msg, kind="info", ttl=4.0):
        # B14: ttl era ignorado (expiracao fixa de 4 s no desenho).
        try:
            ttl = float(ttl)
        except (TypeError, ValueError):
            ttl = 4.0
        ttl = min(60.0, max(0.5, ttl))
        self.notices.append({"msg": msg, "kind": kind,
                             "t": time.time(), "ttl": ttl})
        del self.notices[:-8]      # teto: rajada nao cresce sem limite
        self.dirty = True

    def confirm(self, title, message, on_ok=None):
        """Dialogo de confirmacao (retorna True se o usuario aceitou)."""
        self.confirm_dialog = {"title": title, "msg": message, "on_ok": on_ok}
        self.dirty = True
        return False

    def set_fullscreen(self, on):
        self.fullscreen = bool(on)
        self.dirty = True

    # ---------------- teclado virtual ----------------

    @property
    def keyboard_text(self):
        """Texto digitado no teclado virtual (usado pelo NURA Start)."""
        return self.keyboard.text if self.keyboard else ""

    def open_keyboard(self):
        if self.keyboard is not None:
            self.keyboard.show()
        self.dirty = True

    def show_keyboard(self):
        self.open_keyboard()

    def close_keyboard(self):
        if self.keyboard is not None:
            self.keyboard.hide()
        self.dirty = True

    def toggle_keyboard(self):
        if self.keyboard is not None:
            self.keyboard.toggle()
        self.dirty = True

    def on_key(self, key):
        """Entrega uma tecla ao app em foco (ou ao teclado virtual).

        `key` pode ser uma string ("a", "Return", "BackSpace") ou um
        objeto com .key/.text/.ctrl/.alt/.shift.
        """
        if isinstance(key, str):
            key = _SimpleKey(key)
        if self.key_focus is not None:
            try:
                self.key_focus.on_key(key)
                self.dirty = True
                return
            except Exception as e:
                self.notify("erro no teclado: %s" % e, "err")
        if self.focus is not None:
            try:
                self.focus.on_key(key)
                self.dirty = True
            except Exception as e:
                self.notify("erro no teclado: %s" % e, "err")
        else:
            self.open_keyboard()

    def set_key_focus(self, app):
        """Define qual app recebe as teclas do teclado virtual."""
        self.key_focus = app
        if app is not None:
            self.open_keyboard()
        else:
            self.close_keyboard()
        self.dirty = True

    def clamp_window(self, x, y, w, h):
        x = max(-w + 120, min(DESK_W - 120, x))
        y = max(0, min(DESK_H - self.theme.taskbar_h - h, y))
        return x, y

    def launch(self, cmd, priority=False, on_exit=None):
        """Executa um comando real (usado pelo Start e pelo Game Hub).

        Sem shell (A11): argv via _parse_launch, filho guardado em
        _children e reapado no tick -- nada de zumbi nem de expansao
        de metacaracteres vindos de .desktop/catalogo.

        priority=True (Modo jogo do Game Hub) executa atras do
        wrapper nice/ionice que degrada sem privilegio; on_exit e
        chamado uma vez quando o filho termina e e reapado no tick
        (e assim que o Game Hub restaura o modo jogo ao sair).
        """
        try:
            import subprocess
            argv, extra = _parse_launch(cmd)
            env = None
            if extra:
                env = dict(os.environ)
                env.update(extra)
            self._reap_children()
            exec_argv = _priority_argv(argv) if priority else argv
            proc = subprocess.Popen(exec_argv, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, env=env)
            proc._nura_on_exit = on_exit
            children = getattr(self, "_children", None)
            if children is None:
                children = self._children = []
            children.append(proc)
            self.notify("executado: %s" % " ".join(argv))
            return True
        except Exception as e:
            self.notify("falha ao executar: %s" % e, "err")
            return False

    def _reap_children(self):
        """Colhe filhos de launch() ja terminados (poll, sem bloquear)."""
        children = getattr(self, "_children", None)
        if not children:
            return
        vivos = []
        for proc in children:
            try:
                if proc.poll() is None:
                    vivos.append(proc)
                    continue
            except Exception:
                pass
            on_exit = getattr(proc, "_nura_on_exit", None)
            proc._nura_on_exit = None
            if on_exit is not None:
                try:
                    on_exit()
                except Exception as e:
                    self.notify("callback de saida falhou: %s" % e,
                                "err")
        self._children = vivos

    # ==================================================================
    # desenho
    # ==================================================================

    def render(self):
        p = self.painter
        timings = self.bench_draw
        if timings is not None:
            stamp = time.perf_counter()
        self.paint_background(p)
        if timings is not None:
            now = time.perf_counter()
            timings[0] += now - stamp
            stamp = now
        self.draw_system_widgets(p)
        if timings is not None:
            now = time.perf_counter()
            timings[1] += now - stamp
            stamp = now
        self.draw_windows(p)
        self.draw_taskbar(p)
        if self.start_open:
            self.draw_start_menu(p)
        if self.keyboard is not None:
            self.keyboard.draw(p)
        self.draw_notices(p)
        self.draw_confirm(p)
        self.surface.flush()
        if timings is not None:
            timings[2] += time.perf_counter() - stamp

    def paint_background(self, p):
        """Reusa o fundo opaco com o logo e os icones do desktop."""
        key = (self.theme, self.selected_icon, tuple(self.desktop_icons))
        if self.bg_surface is None or self.bg_cache_key != key:
            self.bg_surface = cairo.ImageSurface(cairo.FORMAT_RGB24,
                                                 DESK_W, DESK_H)
            bc = cairo.Context(self.bg_surface)
            bc.set_source_rgb(*self.theme.bg[:3])
            bc.paint()
            bp = Painter(bc, self.theme)
            if not self.paint_neon_wallpaper(bc):
                draw_wallpaper(bp, DESK_W, DESK_H, 0.0)
                self.draw_logo_center(bp)
            self.draw_desktop_icons(bp)
            self.bg_surface.flush()
            self.bg_cache_key = key
        c = self.ctx
        c.set_operator(cairo.OPERATOR_OVER)
        c.set_source_surface(self.bg_surface, 0, 0)
        c.paint()

    def paint_neon_wallpaper(self, ctx):
        try:
            if os.path.isfile(NEON_WALLPAPER):
                wallpaper = cairo.ImageSurface.create_from_png(NEON_WALLPAPER)
            else:
                import base64 as _b64
                import io as _io
                with open(NEON_WALLPAPER + ".b64", "rb") as fh:
                    raw = _b64.b64decode(fh.read())
                wallpaper = cairo.ImageSurface.create_from_png(_io.BytesIO(raw))
        except (cairo.Error, OSError, ValueError):
            return False
        ctx.set_source_rgb(*self.theme.bg)
        ctx.paint()
        ctx.save()
        ctx.scale(DESK_W / wallpaper.get_width(), DESK_H / wallpaper.get_height())
        ctx.set_source_surface(wallpaper, 0, 0)
        ctx.paint()
        ctx.restore()
        return True

    def draw_logo_center(self, p):
        """Logo NURA OS no centro da area de trabalho."""
        th = self.theme
        cx = DESK_W * 0.50
        cy = DESK_H * 0.48
        s = DESK_H * 0.22
        tri = [(cx, cy - s * 0.52), (cx + s * 0.49, cy + s * 0.33),
               (cx - s * 0.49, cy + s * 0.33)]
        if th.glow:
            for i in range(12, 0, -1):
                p.poly(tri, th.accent, 0.030, filled=False, width=i * 2.8)
        p.poly(tri, th.accent, 0.55, filled=False, width=3.0)
        for scale in (0.86, 1.0):
            p.circle(cx, cy, s * scale, th.accent, 0.28, filled=False, width=2)
        p.round(cx - 264, cy - 41, 528, 82, 12, th.bg, 0.84)
        draw_nura_wordmark(p, cx, cy, 54)

    def desktop_icon_rect(self, index):
        w, h = 136, max(100, self.theme.icon + 26)
        return 26, 26 + index * (h + 12), w, h

    def draw_desktop_icons(self, p):
        th = self.theme
        for i, (name, key) in enumerate(self.desktop_icons):
            x, y, w, h = self.desktop_icon_rect(i)
            sel = (i == self.selected_icon)
            if sel:
                p.round(x, y, w, h, th.radius, th.accent, 0.16)
            self.draw_pinned_icon(p, key, x + w / 2,
                                  y + h * 0.40, int(th.icon * 0.72))
            p.text(name, x + w / 2, y + h - 13, th.font_small,
                   th.text if sel else th.dim, align="center")

    def draw_system_widgets(self, p):
        tm = time.localtime()
        battery = self._battery()
        capacity = battery.get("capacity") if battery is not None else None
        key = (self.theme, tm[:5], battery is not None, capacity, self.monitor)
        left = DESK_W - 466
        if self.widget_cache_key != key:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 466, 380)
            ctx = cairo.Context(surface)
            ctx.translate(-left, 0)
            painter = Painter(ctx, self.theme)
            self.draw_agent_orb(painter)
            self.widget_cache = surface
            self.widget_cache_key = key
        p.ctx.set_source_surface(self.widget_cache, left, 0)
        p.ctx.paint()

    def draw_clock_widget(self, p, tm=None, battery=None):
        """Relogio + data (canto superior direito)."""
        th = self.theme
        w, h = 420, 128
        x = DESK_W - w - 30
        y = 24
        p.panel(x, y, w, h, th.panel, 0.86, r=th.radius + 4, border=True)
        if tm is None:
            tm = time.localtime()
            battery = self._battery()
        hh = "%02d" % tm.tm_hour
        mm = "%02d" % tm.tm_min
        p.text(hh + ":" + mm, x + 28, y + 62, 52, th.text, "bold")
        dias = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado",
                "domingo"]
        meses = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set",
                 "out", "nov", "dez"]
        data = "%s, %d de %s" % (dias[tm.tm_wday][:3].capitalize(), tm.tm_mday,
                                 meses[tm.tm_mon - 1])
        p.text(data, x + 30, y + 98, th.font, th.dim)
        # coluna direita: bateria/temperatura REAIS (quando existirem)
        bx = x + w - 150
        bat = battery
        if bat is not None:
            pct = bat.get("capacity")
            p.round(bx, y + 22, 44, 22, 4, th.text, 0.95, filled=False,
                    width=2)
            p.rect(bx + 45, y + 29, 4, 9, th.text, 0.95)
            if pct is not None:
                p.rect(bx + 3, y + 25, 38 * pct / 100.0, 16, th.ok, 0.95)
            p.text("%d%%" % pct if pct is not None else "--", bx, y + 74,
                   th.font_small, th.text)
        sensor = self.monitor.get("temperature")
        p.icon("temp", bx + 4, y + 98, 18, th.accent)
        label = "%.1f °C (%s)" % (sensor["temp_c"], sensor["type"] or
                                 sensor["zone"]) if sensor else "Indisponível"
        p.text(label, x + w - 16, y + 104, th.font_small, th.dim, align="right")

    def draw_monitor_widget(self, p):
        """Monitor de sistema (CPU / RAM / armazenamento) — dados REAIS."""
        if not self.monitor:
            return
        th = self.theme
        w, h = 420, 176
        x = DESK_W - w - 30
        y = 24 + 128 + 16
        p.panel(x, y, w, h, th.panel, 0.86, r=th.radius + 4, border=True)
        rows = [
            ("CPU", self.monitor.get("cpu_pct"), self.monitor.get("cpu_txt"),
             th.accent),
            ("RAM", self.monitor.get("ram_pct"), self.monitor.get("ram_txt"),
             th.accent),
            ("Armazenamento", self.monitor.get("disk_pct"),
             self.monitor.get("disk_txt"), th.accent2),
        ]
        ry = y + 34
        for (name, pct, txt, col) in rows:
            p.text(name, x + 24, ry, th.font, th.text)
            p.text(txt or "—", x + w - 24, ry, th.font, th.dim, align="right")
            p.progress(x + 24, ry + 12, w - 48, 10,
                       pct if pct is not None else 0.0, col,
                       th.panel_hi)
            ry += 52

    # --- NurArm AI: bola flutuante do agente -------------------------
    # Referencia do Johnny (17/12/2026): orb no canto superior
    # direito, fiscalizando temperatura/memoria, toque abre o painel
    # do assistente existente. Sem animacao continua: redesenha so
    # quando o monitor muda (cache de widgets) ou por minuto.
    def agent_orb_rect(self):
        return (DESK_W - 300, 24, 270, 270)

    def agent_state(self):
        """Estado real do agente, cacheado 30 s (sem expor chave)."""
        now = time.monotonic()
        cache = getattr(self, "_agent_state_cache", None)
        if cache and now - cache[0] < 30:
            return cache[1]
        # Sem assistant.json/chave: modo local dito na bolinha
        # (anel/ponto apagados em draw_agent_orb), nunca fingindo
        # conexao com o Muse so pelo avatar.
        estado = {"online": False, "name": "NurArm AI",
                      "label": "Modo local - sem chave"}
        try:
            import nura_assistant
            cfg = nura_assistant.load_config()
            # Honesto, sem rede e sem expor chave: "Muse conectado"
            # so com provedor Muse (anthropic) E chave presente.
            provedor = str(cfg.get("provider") or "").lower()
            tem_chave = bool(cfg.get("api_key"))
            estado["online"] = tem_chave
            if tem_chave and provedor == "anthropic":
                estado["label"] = "Muse conectado"
            elif tem_chave:
                estado["label"] = "Pronto para ajudar"
            nome = str(cfg.get("name") or "").strip()
            if nome and nome != "Jarvis":
                estado["name"] = nome
        except Exception as e:
            self._log_once("agent-state", e)
        self._agent_state_cache = (now, estado)
        return estado

    def _muse_avatar_surface(self):
        """Avatar real do Muse, decodificado uma vez (cache)."""
        cached = getattr(self, "_muse_avatar_cache", None)
        if cached is not None:
            return cached or None
        surface = None
        try:
            if os.path.isfile(MUSE_AVATAR):
                surface = cairo.ImageSurface.create_from_png(MUSE_AVATAR)
            else:
                import base64 as _b64
                import io as _io
                with open(MUSE_AVATAR + ".b64", "rb") as fh:
                    raw = _b64.b64decode(fh.read())
                surface = cairo.ImageSurface.create_from_png(
                    _io.BytesIO(raw))
            if surface.get_width() < 8 or surface.get_height() < 8:
                surface = None
        except Exception as e:
            self._log_once("muse-avatar", e)
            surface = None
        self._muse_avatar_cache = surface or False
        return surface

    def _draw_muse_avatar(self, p, cx, cy, radius):
        surface = self._muse_avatar_surface()
        if surface is None:
            return False
        ctx = p.ctx
        ctx.save()
        ctx.arc(cx, cy, radius, 0, 6.283185307179586)
        ctx.clip()
        escala = (2 * radius) / max(surface.get_width(),
                                     surface.get_height())
        ctx.translate(cx - surface.get_width() * escala / 2,
                      cy - surface.get_height() * escala / 2)
        ctx.scale(escala, escala)
        ctx.set_source_surface(surface, 0, 0)
        ctx.paint()
        ctx.restore()
        return True

    def draw_agent_orb(self, p):
        # cache: orb redesenha so quando estado/monitor mudam
        estado0 = self.agent_state()
        mon = self.monitor or {}
        sensor0 = mon.get("temperature") or {}
        chave = (self.theme, estado0["online"], estado0["name"],
                 estado0.get("label"),
                 sensor0.get("temp_c"), mon.get("ram_txt"))
        cache = getattr(self, "_orb_cache", None)
        if cache and cache[0] == chave:
            p.ctx.set_source_surface(cache[1], DESK_W - 466, 0)
            p.ctx.paint()
            return
        destino = p
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 466, 380)
        ctx = cairo.Context(surface)
        ctx.translate(-(DESK_W - 466), 0)
        p = Painter(ctx, self.theme)
        th = self.theme
        x, y, w, h = self.agent_orb_rect()
        cx, cy, r = x + w / 2, y + 118, 104
        estado = self.agent_state()
        online = estado["online"]
        cor = th.accent if online else th.dim
        # aneis neon (estaticos; sem custo por quadro alem do cache)
        for rr, alpha, width in ((r + 14, 0.20, 10), (r + 6, 0.45, 3),
                                 (r, 0.95, 3), (r - 12, 0.35, 2)):
            p.circle(cx, cy, rr, cor, alpha, filled=False, width=width)
        p.circle(cx, cy, r - 14, th.panel, 0.92)
        if not self._draw_muse_avatar(p, cx, cy, r - 14):
            # fallback: avatar de capuz simplificado
            p.circle(cx, cy - 18, 46, cor, 0.28)
            p.circle(cx, cy - 8, 34, (0.92, 0.76, 0.62), 1.0)
            p.circle(cx - 13, cy - 14, 4, th.bg, 1.0)
            p.circle(cx + 13, cy - 14, 4, th.bg, 1.0)
            p.line(cx - 10, cy + 8, cx + 10, cy + 8, th.bg, 3, 0.9)
            p.round(cx - 42, cy + 24, 84, 44, 20, th.panel_hi, 0.95)
        # ondas de voz dos dois lados
        for lado in (-1, 1):
            for i, altura in enumerate((14, 30, 44, 30, 14)):
                bx = cx + lado * (58 + i * 9)
                p.line(bx, cy - altura / 2, bx, cy + altura / 2,
                       cor, 4, 0.85)
        # cartao de estado abaixo da bola
        card_y = y + 238
        p.panel(x - 40, card_y, w + 10, 104, th.panel, 0.92,
                r=14, border=True)
        p.text(estado["name"], x - 18, card_y + 34, th.font_title,
               th.text, "bold")
        p.circle(x + w - 42, card_y + 26, 7,
                 th.ok if online else th.dim, 1.0)
        p.text(estado.get("label") or "Modo local - sem chave",
               x - 18, card_y + 62, th.font_small, th.dim)
        sensor = (self.monitor or {}).get("temperature")
        temp = ("%.0f °C" % sensor["temp_c"]) if sensor else "-- °C"
        ram = (self.monitor or {}).get("ram_txt") or "--"
        p.text("%s · RAM %s" % (temp, ram), x - 18, card_y + 88,
               th.font_small, cor)
        surface.flush()
        self._orb_cache = (chave, surface)
        destino.ctx.set_source_surface(surface, DESK_W - 466, 0)
        destino.ctx.paint()

    def _agent_orb_tap(self, x, y):
        ox, oy, ow, oh = self.agent_orb_rect()
        if ox - 40 <= x <= ox + ow and oy <= y <= oy + oh + 110:
            abrir = getattr(self, "activate_app", None) or self.open_app
            abrir("assistant")
            self.dirty = True
            return True
        return False

    def draw_windows(self, p):
        for win in self.windows:
            win.draw(p)

    def draw_taskbar(self, p):
        th = self.theme
        c = p.ctx
        h = th.taskbar_h
        y = DESK_H - h
        # fundo translucido
        c.set_source_rgba(th.panel[0], th.panel[1], th.panel[2], 0.92)
        c.rectangle(0, y, DESK_W, h)
        c.fill()
        c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.35)
        c.set_line_width(1.0)
        c.move_to(0, y + 0.5)
        c.line_to(DESK_W, y + 0.5)
        c.stroke()

        # --- botao Iniciar (4 quadrados) ---
        bx, by, bs = 18, y + (h - 38) // 2, 38
        pressed = self.pressed.get("start")
        p.round(bx, by, bs, bs, 9, th.accent,
                0.40 if pressed else (0.26 if self.start_open else 0.20))
        q = bs / 2.0 - 4
        gx, gy = bx + 7, by + 7
        for i in range(2):
            for j in range(2):
                p.rect(gx + j * (q + 3), gy + i * (q + 3), q, q, th.text, 0.95)
        p.text("NURA Start", bx + bs + 16, y + h / 2 + th.font * 0.38, th.font_title,
               th.text, "bold")

        # --- busca ---
        sx = bx + bs + 150
        sw = 210
        p.round(sx, y + (h - 38) // 2, sw, 38, 19, th.panel_hi, 0.75)
        p.icon("search", sx + 24, y + h / 2, 20, th.dim)
        p.text("Pesquisar", sx + 44, y + h / 2 + 6, th.font, th.dim)

        # --- aplicativos fixados ---
        px = sx + sw + 26
        for key in self.pinned:
            self.draw_pinned_icon(p, key, px + 26, y + h / 2, 34)
            if any(win.app_key == key for win in self.windows):
                p.rect(px + 14, y + h - 8, 24, 3, th.accent)
            px += 62

        # --- indicadores (reais) ---
        ix = DESK_W - 300
        if self._has_bluetooth():
            p.icon("bluetooth", ix, y + h / 2, 22, th.accent)
            ix += 34
        if self._has_wifi():
            p.icon("wifi", ix, y + h / 2, 22, th.accent)
            ix += 34
        bat = self._battery()
        if bat is not None:
            pct = bat.get("capacity")
            col = th.ok if (pct is None or pct > 20) else th.err
            p.round(ix, y + h / 2 - 10, 34, 19, 4, th.text, 0.95, filled=False,
                    width=2)
            p.rect(ix + 35, y + h / 2 - 4, 4, 8, th.text, 0.95)
            if pct is not None:
                p.rect(ix + 3, y + h / 2 - 7, 28 * pct / 100.0, 13, col, 0.95)
            p.text("%d%%" % pct if pct is not None else "--", ix + 48,
                   y + h / 2 + 6, th.font_small, th.text)
            ix += 100
        if self._has_audio():
            p.icon("volume", ix, y + h / 2, 22, th.text)
            ix += 34

        # --- relogio ---
        tm = time.localtime()
        p.text("%02d:%02d" % (tm.tm_hour, tm.tm_min), DESK_W - 58,
               y + h / 2 + th.font * 0.38, th.font_title, th.text, "bold",
               align="center")

    def pinned_icon(self, key):
        return {"explorer": "folder", "terminal": "terminal",
                "control": "gear", "performance": "ram",
                "games": "gamepad"}.get(key, "grid")

    def draw_pinned_icon(self, p, key, cx, cy, size):
        """Icone do item fixado: colorido (app) ou vetorial (sistema)."""
        th = self.theme
        icon = self.pinned_icon(key)
        if icon in ("folder", "terminal", "gamepad", "monitor", "globe",
                    "store", "gear"):
            p.app_icon(icon, cx, cy, size)
        else:
            p.icon(icon, cx, cy, size, th.accent)

    def draw_start_menu(self, p):
        """Menu Iniciar (delegado ao NURA Start quando disponivel)."""
        if self.start_window is not None:
            # se a janela do Start ja esta na pilha, ela foi desenhada
            # por draw_windows() — nao desenhar de novo
            if self.start_window not in self.windows:
                self.start_window.draw(p)
            return
        th = self.theme
        w, h = 620, 660
        x, y = 150, DESK_H - th.taskbar_h - h - 18
        p.panel(x, y, w, h, th.panel, 0.97, r=14)
        p.text("NURA OS", x + 28, y + 52, 30, th.accent, "bold")
        p.text(self.theme.name, x + 28, y + 80, th.font_small, th.dim)
        p.rect(x + 28, y + 100, w - 56, 1, th.accent, 0.18)
        rows = [("Terminal", "terminal"), ("Arquivos", "folder"),
                ("Configuracoes", "gear"), ("Performance", "ram"),
                ("Game Hub", "gamepad")]
        ry = y + 146
        for (name, icon) in rows:
            p.round(x + 22, ry - 26, w - 44, 50, 8, th.panel_hi, 0.55)
            p.app_icon(icon, x + 50, ry - 1, 30)
            p.text(name, x + 78, ry + 7, th.font + 3, th.text)
            ry += 60
        ry += 10
        for (name, icon) in (("Desligar", "power"), ("Reiniciar", "refresh")):
            p.round(x + 22, ry - 26, w - 44, 50, 8, th.panel_hi, 0.4)
            p.icon(icon, x + 50, ry - 1, 26, th.warn)
            p.text(name, x + 78, ry + 7, th.font + 3, th.text)
            ry += 58

    def draw_notices(self, p):
        th = self.theme
        now = time.time()
        self.notices = [n for n in self.notices
                        if now - n["t"] < n.get("ttl", 4.0)]
        y = DESK_H - th.taskbar_h - 20
        for n in self.notices:
            w = p.tw(n["msg"], th.font) + 40
            col = {"err": th.err, "warn": th.warn}.get(n["kind"], th.accent)
            p.panel(DESK_W - w - 24, y - 34, w, 42, th.panel, 0.96, r=10)
            p.rect(DESK_W - w - 24, y - 34, 4, 42, col, 0.95)
            p.text(n["msg"], DESK_W - w - 6, y - 7, th.font, th.text)
            y -= 50

    def draw_confirm(self, p):
        dlg = getattr(self, "confirm_dialog", None)
        if not dlg:
            return
        th = self.theme
        w, h = 620, 240
        x = (DESK_W - w) // 2
        y = (DESK_H - h) // 2
        p.round(0, 0, DESK_W, DESK_H, 0, (0, 0, 0), 0.55)
        p.panel(x, y, w, h, th.panel, 0.98, r=14)
        p.text(dlg["title"], x + 28, y + 48, th.font_title, th.accent, "bold")
        p.text(dlg["msg"], x + 28, y + 92, th.font, th.text)
        bw, bh = 160, 48
        by = y + h - bh - 24
        self.confirm_rects = {
            "ok": (x + w - bw * 2 - 48, by, bw, bh),
            "cancel": (x + w - bw - 24, by, bw, bh),
        }
        p.round(self.confirm_rects["ok"][0], by, bw, bh, th.radius,
                th.accent, 0.85)
        p.text("Confirmar", self.confirm_rects["ok"][0] + bw / 2,
               by + bh / 2 + 6, th.font, (0.02, 0.03, 0.05), "bold",
               align="center")
        p.round(self.confirm_rects["cancel"][0], by, bw, bh, th.radius,
                th.panel_hi, 0.9)
        p.text("Cancelar", self.confirm_rects["cancel"][0] + bw / 2,
               by + bh / 2 + 6, th.font, th.text, align="center")

    # ==================================================================
    # dados reais (usados nos widgets)
    # ==================================================================

    def _battery(self):
        # M7: cache de 10 s -- era leitura de sysfs 2x por render
        # (widget + barra). Percentual nao muda nessa escala.
        cache = getattr(self, "_battery_cache", None)
        agora = time.monotonic()
        if cache is not None and agora - cache[0] < 10.0:
            return cache[1]
        valor = self._battery_uncached()
        self._battery_cache = (agora, valor)
        return valor

    def _battery_uncached(self):
        if self.sysinfo is not None:
            try:
                return self.sysinfo.battery()
            except Exception as e:
                self._log_once("battery", e)
                return None
        try:
            base = "/sys/class/power_supply"
            for d in sorted(os.listdir(base)):
                p = os.path.join(base, d)
                if not os.path.exists(os.path.join(p, "type")):
                    continue
                with open(os.path.join(p, "type")) as f:
                    if f.read().strip() != "Battery":
                        continue
                out = {"name": d}
                try:
                    with open(os.path.join(p, "capacity")) as f:
                        cap = int(f.read().strip())
                    if not 0 <= cap <= 100:
                        continue
                    out["capacity"] = cap
                except Exception:
                    continue  # sem leitura: nao inventa bateria
                try:
                    with open(os.path.join(p, "status")) as f:
                        out["status"] = f.read().strip()
                except Exception:
                    out["status"] = None
                return out
        except Exception:
            pass
        return None

    def _temperature(self):
        if self.sysinfo is not None:
            try:
                zones = self.sysinfo.thermal_zones()
                return next((zone for zone in zones
                             if zone.get("temp_c") is not None), None)
            except Exception as e:
                self._log_once("temperature", e)
        return None

    def _has_wifi(self):
        return os.path.exists("/sys/class/net/wlan0")

    def _has_bluetooth(self):
        d = "/sys/class/bluetooth"
        if os.path.isdir(d):
            try:
                return any(n.startswith("hci") for n in os.listdir(d))
            except Exception:
                return False
        return False

    def _has_audio(self):
        return os.path.isdir("/proc/asound")

    def update_monitor(self):
        """Atualiza os dados do widget de monitor (a cada 2 s).

        Retorna True se algo exibido mudou (e marca dirty)."""
        if self.sysinfo is None:
            return False
        m = {"temperature": self._temperature()}
        try:
            usage = self.sysinfo.cpu_usage()
            total = usage.get("total") if usage else None
            if total is not None:
                m["cpu_pct"] = total
                m["cpu_txt"] = "%d%%" % round(total * 100)
            else:
                m["cpu_pct"] = None
                m["cpu_txt"] = None
        except Exception:
            m["cpu_pct"] = None
            m["cpu_txt"] = None
        try:
            ram = self.sysinfo.ram_info()
            if ram:
                pct = ram.get("used_pct")
                m["ram_pct"] = pct / 100 if pct is not None else None
                m["ram_txt"] = "%s / %s" % (
                    _fmt_kb(ram.get("used_kb")), _fmt_kb(ram.get("total_kb")))
        except Exception:
            m["ram_pct"] = None
        try:
            st = self.sysinfo.storage_info("/")
            if st:
                pct = st.get("used_pct")
                m["disk_pct"] = pct / 100 if pct is not None else None
                m["disk_txt"] = "%s / %s" % (_fmt_bytes(st.get("used")),
                                             _fmt_bytes(st.get("total")))
        except Exception:
            m["disk_pct"] = None
        # M7: so redesenha se o que e exibido mudou (antes sujava a
        # cada 2 s mesmo com os mesmos valores)
        def chave(d):
            temp = d.get("temperature") or {}
            return (temp.get("temp_c"), d.get("cpu_txt"),
                    d.get("ram_txt"), d.get("disk_txt"),
                    tuple(round(d[k], 3) if isinstance(d.get(k), float)
                          else d.get(k)
                          for k in ("cpu_pct", "ram_pct", "disk_pct")))
        mudou = chave(m) != chave(getattr(self, "monitor", {}) or {})
        self.monitor = m
        if mudou:
            self.dirty = True
        return mudou

    # ==================================================================
    # interacao
    # ==================================================================

    def on_touch(self, ev):
        """Roteia o evento de toque."""
        # 0) teclado virtual (esta por cima de tudo)
        if self.keyboard is not None and self.keyboard.visible:
            if self.keyboard.on_touch(ev):
                self.dirty = True
                return

        # 1) dialogo de confirmacao tem prioridade
        dlg = getattr(self, "confirm_dialog", None)
        if dlg:
            rects = getattr(self, "confirm_rects", {})
            if ev.type == "tap":
                for key, (x, y, w, h) in rects.items():
                    if x <= ev.x <= x + w and y <= ev.y <= y + h:
                        cb = dlg.get("on_ok")
                        self.confirm_dialog = None
                        self.dirty = True
                        if key == "ok" and cb:
                            try:
                                cb()
                            except Exception as e:
                                self.notify("falha: %s" % e, "err")
                        return
            return

        # 2) barra de tarefas
        if self._taskbar_touch(ev):
            return

        # 3) janelas (de cima para baixo)
        for win in reversed(self.windows):
            if win.contains(ev.x, ev.y) or win.dragging or win.resizing:
                consumido = False
                try:
                    consumido = bool(win.on_touch(ev))
                except Exception as e:
                    # um app com defeito nao pode derrubar o desktop
                    self.notify("erro em %s: %s" %
                                (getattr(win.app, "title", "app"), e), "err")
                if consumido:
                    self.focus_window(win)
                    self.dirty = True
                    return
                break

        # 4) menu Iniciar (se aberto e fora dele -> fecha)
        if self.start_open and self.start_window is not None:
            if not self.start_window.contains(ev.x, ev.y):
                if ev.type == "tap":
                    self.start_open = False
                    self.dirty = True
                return

        # 4b) bola flutuante NurArm AI: depois das janelas, para
        # nao roubar toque de janela sobreposta; antes dos icones
        if ev.type == "tap" and self._agent_orb_tap(ev.x, ev.y):
            return

        # 5) area de trabalho: icones
        if ev.type == "tap":
            self._desktop_icon_tap(ev.x, ev.y)

    def _taskbar_touch(self, ev):
        th = self.theme
        h = th.taskbar_h
        y = DESK_H - h
        if not (y <= ev.y <= DESK_H):
            return False
        if ev.type == "down":
            if 18 <= ev.x < 18 + 38 + 150:
                self.pressed["start"] = True
                self.dirty = True
                return True
            sx = 18 + 38 + 150
            if sx <= ev.x <= sx + 210:
                self.pressed["search"] = True
                self.dirty = True
                return True
            px = sx + 210 + 26
            for key in self.pinned:
                if px <= ev.x <= px + 52:
                    self.pressed["pin:" + key] = True
                    self.dirty = True
                    return True
                px += 62
        elif ev.type == "up":
            for k in list(self.pressed):
                self.pressed.pop(k, None)
            self.dirty = True
        elif ev.type == "tap":
            if 18 <= ev.x < 18 + 38 + 150:
                self.toggle_start()
                return True
            sx = 18 + 38 + 150
            if sx <= ev.x <= sx + 210:
                self.notify("pesquisa: em breve (use o NURA Start)", "info")
                return True
            px = sx + 210 + 26
            for key in self.pinned:
                if px <= ev.x <= px + 52:
                    self.activate_app(key)
                    return True
                px += 62
        return False

    def toggle_start(self):
        self.start_open = not self.start_open
        if self.start_open:
            if self.start_app is None and StartApp is not None:
                try:
                    self.start_app = StartApp(shell=self)
                except Exception as e:
                    self.notify("NURA Start indisponivel: %s" % e, "err")
                    self.start_app = None
            if self.start_app is not None:
                try:
                    self.start_app.on_open()
                except Exception as e:
                    self._log_once("start-on_open", e)
        self.dirty = True

    def activate_app(self, key):
        for win in reversed(self.windows):
            if win.app_key == key:
                self.focus_window(win)
                return win
        return self.open_app(key)

    def _desktop_icon_tap(self, x, y):
        for i, (_, key) in enumerate(self.desktop_icons):
            left, top, width, height = self.desktop_icon_rect(i)
            if left <= x < left + width and top <= y < top + height:
                self.selected_icon = i
                self.activate_app(key)
                self.dirty = True
                return

    # ==================================================================
    # laco principal
    # ==================================================================

    def _mark_damage(self, rect=None):
        """Marca redesenho (M6). rect=(x,y,w,h) conhecido limita a
        copia do present(); sem rect, dano integral (seguro)."""
        self.dirty = True
        if rect is None:
            self._damage_rects = None      # integral
        elif isinstance(getattr(self, "_damage_rects", None), list):
            if len(self._damage_rects) < 32:
                self._damage_rects.append(tuple(rect))
            else:
                self._damage_rects = None
        # _damage_rects None = ja integral; retangulo nao reduz
        self._damage_known = isinstance(
            getattr(self, "_damage_rects", None), list)

    def tick(self):
        """Um quadro. Retorna True se renderizou (atividade, M7)."""
        now = time.time()
        self._reap_children()
        dt = now - self.last_frame
        self.last_frame = now
        # dirty herdado de fora do tick: origem desconhecida, integral
        if self.dirty:
            self._damage_rects = None
            self._damage_known = False
        else:
            self._damage_rects = []
            self._damage_known = True
        # dados do monitor a cada 2 s (dano = area dos widgets)
        if now - self._monitor_at > 2.0:
            self._monitor_at = now
            era_dirty = self.dirty
            if self.update_monitor() and not era_dirty:
                self.dirty = False
                self._mark_damage((DESK_W - 466, 0, 466, 380))
        # M7: relogio exibido e HH:MM -- suja por minuto, nao a 1 Hz;
        # dano = widget do relogio + relogio da barra (M6)
        if int(now // 60) != int((now - dt) // 60):
            self._mark_damage((DESK_W - 466, 0, 466, 380))
            self._mark_damage((DESK_W - 340, DESK_H - 72, 340, 72))
        if any(now - notice["t"] >= notice.get("ttl", 4.0)
               for notice in self.notices):
            self._mark_damage()
        avisos_antes = len(self.notices)
        for win in list(self.windows):
            if not self._on_tick_allowed(win, now):
                continue    # B5: em backoff apos falhas seguidas
            origem = "on_tick:%s" % getattr(win.app, "title", "app")
            try:
                # None preserva atualizacoes continuas de aplicativos antigos.
                if win.on_tick(dt) is not False:
                    # dano = retangulo da janela (com margem p/ sombra)
                    self._mark_damage((win.x - 16, win.y - 16,
                                       win.w + 32, win.h + 32))
                self._log_clear(origem)
                self._on_tick_ok(win)
            except Exception as e:
                # app que falha em on_tick nao derruba o desktop, mas
                # tambem nao some: log uma vez por app (M21) e
                # backoff para nao repetir a 45 Hz (B5).
                self._log_once(origem, e)
                self._on_tick_failed(win, now)
        if len(self.notices) != avisos_antes:
            self._mark_damage()
        if self.reader is not None:
            era_dirty = self.dirty
            self._pump_input()
            if self.dirty and not era_dirty and \
                    getattr(self, "_damage_known", False) and \
                    not self._damage_rects:
                # toque sem dano registrado: integral (seguro)
                self._damage_rects = None
                self._damage_known = False
        if not self.dirty and self.bench_timings is None:
            return False
        self.dirty = False
        damage = getattr(self, "_damage_rects", None)
        self._damage_rects = []
        self._damage_known = True
        if self.bench_timings is not None:
            start = time.perf_counter()
        self.render()
        if self.bench_timings is not None:
            rendered = time.perf_counter()
        if getattr(self.fb, "supports_damage", False):
            self.fb.present(self.surface, rotation=90,
                            timings=self.bench_timings, damage=damage)
        elif self.bench_timings is None:
            self.fb.present(self.surface, rotation=90)
        else:
            self.fb.present(self.surface, rotation=90, timings=self.bench_timings)
        presented_at = time.monotonic()
        if self._last_present_at is not None:
            self.fps = 1.0 / max(presented_at - self._last_present_at, 0.001)
        self._last_present_at = presented_at
        self.frames += 1
        self._frame_failures = 0
        if self.frames == 1:
            self._note_frame_ok()
        if self.bench_timings is not None:
            self.bench_timings[0] += rendered - start
            self.bench_timings[1] += time.perf_counter() - rendered
        return True

    def _pump_input(self):
        """Retorna True se despachou algum evento (atividade/dano)."""
        eventos = self.reader.poll() or []
        if time.monotonic() < getattr(self, "_input_grace_until", 0.0):
            if eventos:
                self._log("descartando %d evento(s) de toque do boot"
                      % len(eventos))
            gesture = getattr(self, "gesture", None)
            if gesture is not None:
                gesture.reset()
            return False
        for ev in eventos:
            self._dispatch(ev)
        # Toque prolongado: o tick precisa rodar mesmo sem eventos
        # novos (dedo parado nao gera evento) e o gesto reconhecido
        # vai direto para a UI -- devolve-lo ao feed() o descartaria,
        # porque o feed() so entende down/move/up brutos.
        gesture = getattr(self, "gesture", None)
        gestos = gesture.tick(time.time()) if gesture is not None else []
        for g in gestos:
            self.on_touch(g)
        return bool(eventos or gestos)

    def _dispatch(self, ev):
        gestures = self.gesture.feed(ev)
        for g in gestures:
            self.on_touch(g)
        # O "down" bruto precisa chegar a UI: e ele que arma o
        # arrastar/redimensionar da janela, o estado pressionado da
        # barra de tarefas e o do teclado (o feed() nao gera gesto
        # para down, entao nao ha duplicacao).
        if ev.type in ("down", "cancel"):
            # cancel (SYN_DROPPED) precisa encerrar arrasto/pressed
            # na UI sem virar tap; o feed() ja resetou o gesto.
            self.on_touch(ev)
        # Um tap ja representa o ciclo down+up. Reenviar o "up" bruto
        # poderia acionar a mesma tecla duas vezes. Arrastos ainda precisam
        # do "up" bruto para encerrar o movimento da janela.
        elif ev.type == "up" and not any(g.type == "tap" for g in gestures):
            self.on_touch(ev)

    def logout(self):
        """End the shell normally so its wrapper can restore the X11 fallback."""
        self.running = False
        return True

    # ==================================================================
    # recuperacao (C4): alimenta o fail-safe de nura_recovery
    # ==================================================================

    def _recovery(self):
        # getattr/globals: instancias montadas sem __init__ (testes que
        # extraem a classe) nao tem o atributo; sem modulo, e no-op.
        mod = getattr(self, "_recovery_module", None)
        if mod is None:
            mod = globals().get("nura_recovery")
        return mod

    def _note_frame_ok(self):
        """Primeiro quadro apresentado: a sessao grafica subiu bem."""
        if getattr(self, "_recovery_success_recorded", False):
            return
        self._recovery_success_recorded = True
        mod = self._recovery()
        if mod is not None:
            try:
                mod.record_success()
            except Exception as e:
                self._log_once("recovery-record_success", e)

    def _note_frame_failure(self, exc):
        """Excecao num quadro: registra e devolve falhas seguidas."""
        self._frame_failures = getattr(self, "_frame_failures", 0) + 1
        mod = self._recovery()
        if mod is not None:
            try:
                mod.record_failure("quadro: %s" % (exc,))
            except Exception as e:
                self._log_once("recovery-record_failure", e)
        return self._frame_failures

    def _close_resources(self):
        # reader e fb podem ser o mesmo objeto (backend X11 do
        # desktop v9); fechar uma vez so, e tolerar quem nao tem
        # close() (o backend X11 nao tem).
        vistos = set()
        for recurso in (getattr(self, "reader", None),
                        getattr(self, "fb", None)):
            if recurso is None or id(recurso) in vistos:
                continue
            vistos.add(id(recurso))
            fechar = getattr(recurso, "close", None)
            if fechar is not None:
                try:
                    fechar()
                except Exception as e:
                    self._log_once("close:%s" % type(recurso).__name__, e)

    def run(self, fps=20, frames=None, idle_fps=8):
        """Laco principal com FPS adaptativo (M7): `fps` interagindo
        (quadro renderizado ha <1,5 s), `idle_fps` ocioso -- sem
        wakeups a 45 Hz nem polling X continuo em repouso."""
        n = 0
        ultima_atividade = time.monotonic()
        try:
            while getattr(self, "running", True) and (frames is None or n < frames):
                t0 = time.time()
                try:
                    if self.tick() or self.dirty:
                        ultima_atividade = time.monotonic()
                except Exception as e:
                    self.dirty = True   # tenta de novo no proximo tick
                    # Um quadro quebrado nao derruba o desktop de
                    # imediato, mas alimenta o fail-safe: apos 3
                    # falhas seguidas o laco desiste (e o servico de
                    # inicializacao mantem o console na proxima vez).
                    if self._note_frame_failure(e) >= 3:
                        raise
                n += 1
                ativo = time.monotonic() - ultima_atividade < 1.5
                dt = 1.0 / (fps if ativo else max(1, idle_fps))
                rest = dt - (time.time() - t0)
                if rest > 0:
                    time.sleep(rest)
        finally:
            self._close_resources()


class _SimpleKey(object):
    """Tecla minima entregue ao app (compatibilidade com o Terminal)."""

    __slots__ = ("key", "text", "ctrl", "alt", "shift")

    def __init__(self, key, text="", ctrl=False, alt=False, shift=False):
        self.key = key
        self.text = text
        self.ctrl = ctrl
        self.alt = alt
        self.shift = shift

    def __repr__(self):
        return "<key %s>" % self.key


def _fmt_kb(kb):
    return _fmt_bytes(kb * 1024 if kb is not None else None)


def _fmt_bytes(b):
    if b is None:
        return "--"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if b < 1024:
            return "%.1f %s" % (b, unit)
        b /= 1024.0
    return "%.1f PiB" % b


class TouchTest(object):
    """Modo de teste de toque: mostra um retículo na posicao do dedo.

    Uso:  python3 nura_shell.py --touch-test
    Serve para conferir, no aparelho real, se a imagem e o toque estao
    alinhados depois da rotacao de 90 graus.
    """

    def __init__(self, shell):
        self.shell = shell
        self.point = None
        self.raw = None
        self.history = []

    def draw(self, p):
        th = p.theme
        if self.point is None:
            p.text("Toque em qualquer ponto da tela para testar o mapeamento",
                   DESK_W / 2, DESK_H / 2, th.font_title, th.text,
                   align="center")
            return
        x, y = self.point
        c = p.ctx
        c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.95)
        c.set_line_width(2.0)
        c.arc(x, y, 26, 0, 6.2831853)
        c.stroke()
        c.move_to(x - 46, y)
        c.line_to(x + 46, y)
        c.move_to(x, y - 46)
        c.line_to(x, y + 46)
        c.stroke()
        p.panel(x + 60, y - 40, 340, 80, th.panel, 0.92, r=8)
        p.text("paisagem: %d, %d" % (x, y), x + 76, y - 12, th.font, th.text)
        raw = ("indisponível" if self.raw is None or None in self.raw
               else "%d, %d" % self.raw)
        p.text("painel:    " + raw, x + 76, y + 10,
               th.font_small, th.dim)
        p.text("toques:   %d" % len(self.history), x + 76, y + 30,
               th.font_small, th.dim)



def _copiar_mock_legado(png, destino="/tmp/nura-shell.png"):
    """Copia de compatibilidade do --mock para o CI (B12).

    O PNG primario fica no diretorio privado 0700 do mkdtemp. Os
    workflows atuais ainda copiam /tmp/nura-shell.png, entao gravamos
    tambem essa copia -- mas somente criando o arquivo do zero:
    O_CREAT|O_EXCL|O_NOFOLLOW, nascendo 0600. Se ja existir qualquer
    coisa nesse caminho (arquivo ou symlink pre-plantado), nao
    seguimos nem sobrescrevemos; apenas avisamos e o primario
    continua valido. Ao final abrimos p/ 0644: e uma previa sintetica
    do desktop (sem segredo) e o job Alpine copia como root p/ um
    diretorio que o upload-artifact le como outro usuario -- com
    0600 o zip do artefato falha (visto no CI do PR dos baixos).
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(destino, flags, 0o600)
    except OSError as exc:
        print("[nura] aviso: copia legada %s nao gravada (%s); "
              "use o caminho primario impresso acima" % (destino, exc),
              file=sys.stderr)
        return False
    try:
        with os.fdopen(fd, "wb") as saida, open(png, "rb") as entrada:
            while True:
                bloco = entrada.read(65536)
                if not bloco:
                    break
                saida.write(bloco)
            os.fchmod(saida.fileno(), 0o644)
    except OSError as exc:
        print("[nura] aviso: copia legada %s falhou (%s)"
              % (destino, exc), file=sys.stderr)
        return False
    print("[nura] copia legada (CI) em %s" % destino)
    return True


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    mock = None
    theme = "neon"
    bench = 0
    touch_test = False
    for a in argv:
        if a == "--mock":
            mock = True
        elif a == "--touch-test":
            touch_test = True
        elif a.startswith("--theme="):
            theme = a.split("=", 1)[1]
        elif a.startswith("--bench"):
            bench = int(a.split("=")[1]) if "=" in a else 60

    mock_dir = None
    if mock:
        # B12: diretorio privado 0700 com nomes dentro dele, em vez
        # de /tmp/nura-fb.mock e /tmp/nura-shell.png previsiveis
        # (symlink pre-plantado / vazamento conforme umask). A copia
        # legada p/ o CI e criada depois, so via O_EXCL|O_NOFOLLOW
        # (ver _copiar_mock_legado).
        mock_dir = tempfile.mkdtemp(prefix="nura-mock-")
        os.chmod(mock_dir, 0o700)
        mock = os.path.join(mock_dir, "fb.mock")
        fd = os.open(mock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.truncate(4352 * 1920)

    boot_progress = None
    if "--native-boot" in argv and not (mock or bench or touch_test):
        from nura_boot_native import NativeBoot
        boot_progress = NativeBoot()
    elif "--boot-progress" in argv and not (mock or bench or touch_test):
        from nura_splash import BootProgress
        boot_progress = BootProgress()
    sh = NuraShell(mock=mock, theme=theme, boot_progress=boot_progress)
    if boot_progress is not None:
        sh.update_monitor()
        sh.render()
        boot_progress(sh.fb, 4)
        if hasattr(boot_progress, "finish"):
            boot_progress.finish(sh.fb)
            boot_progress.reveal(sh.fb, sh.surface)
        else:
            sh.fb.present(sh.surface, rotation=90)
        del boot_progress
    tt = TouchTest(sh) if touch_test else None

    if bench:
        # mede o desempenho real do aparelho
        import resource
        scenarios = (False, True) if os.environ.get("NURA_BENCH_SCENARIOS") == "1" else (False,)
        for interactive in scenarios:
            print("[bench] cenario: %s" % ("interacao automatizada" if interactive else "repouso"))
            sh.bench_timings = [0.0, 0.0, 0.0, 0.0]
            sh.bench_draw = [0.0, 0.0, 0.0]
            t0 = time.monotonic()
            n = 0
            slot = -1
            control = None
            while time.monotonic() - t0 < bench:
                if interactive:
                    step = int((time.monotonic() - t0) / 1.5)
                    if step != slot:
                        slot = step
                        if step % 4 in (0, 1):
                            sh.toggle_start()
                        elif step % 4 == 2:
                            control = sh.open_app("control")
                        elif control is not None:
                            sh.close_window(control)
                            control = None
                sh.tick()
                n += 1
            dt = time.monotonic() - t0
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
            print("[bench] %d quadros em %.2f s -> %.1f fps" %
                  (n, dt, n / dt))
            print("[bench] RAM maxima: %.1f MB" % rss)
            print("[bench] por quadro: %.1f ms" % (dt / n * 1000))
            draw, present, rotation, copy = sh.bench_timings
            print("[bench] desenho: %.1f ms/quadro" % (draw / n * 1000))
            print("[bench] framebuffer: %.1f ms/quadro" % (present / n * 1000))
            print("[bench] rotacao: %.1f ms/quadro" % (rotation / n * 1000))
            print("[bench] copia: %.1f ms/quadro" % (copy / n * 1000))
            for label, elapsed in zip(("fundo e icones", "relogio e monitor",
                                       "janelas e sobreposicoes"), sh.bench_draw):
                print("[bench] %s: %.1f ms/quadro" % (label, elapsed / n * 1000))
        return 0

    if mock:
        sh.update_monitor()
        sh.tick()
        png = os.path.join(mock_dir, "nura-shell.png")
        sh.surface.write_to_png(png)
        os.chmod(png, 0o600)
        print("[nura] frame gravado em %s" % png)
        _copiar_mock_legado(png)
        return 0

    # --- laco principal no aparelho ---
    if tt is not None:
        orig_render = sh.render

        def render_com_teste():
            orig_render()
            tt.draw(sh.painter)
        sh.render = render_com_teste
        orig_touch = sh.on_touch

        def touch_com_teste(ev):
            if ev.type in ("down", "tap"):
                tt.point = (ev.x, ev.y)
                if sh.reader is not None:
                    pass
                tt.history.append((ev.x, ev.y))
            return orig_touch(ev)
        sh.on_touch = touch_com_teste

    sh.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

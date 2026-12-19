#!/usr/bin/env python3
"""Regressao B1-B5 da auditoria estatica de 16/12/2026 (desktop v9).

Sem X, sem cairo, sem aparelho: importa desktop.py (so o topo do
modulo roda) e extrai NuraShell das duas arvores, como os testes
existentes.

  B1  Chromium com limites de cache/processos e escala configuravel
      validada (A/B 1,25x1,5 sem editar codigo);
  B2  adocao de janela por _NET_WM_PID (sem PID so na janela curta
      pos-lancamento) e handler de erros X com teto de `bad`/log;
  B3  poll() com teto de eventos por quadro + move coalescido e
      formato de pixel validado uma vez;
  B4  Matchbox por caminho absoluto, pipe drenado com teto e EOF
      sem newline tratado sem esperar o timeout;
  B5  stdin DEVNULL/stderr com cauda limitada no Chromium e
      log+backoff do on_tick que falha (nas duas arvores do shell).
"""
import ast
import contextlib
import ctypes
import importlib.util
import io
import os
import sys
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import Mock

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.join(HERE, "..", "v9", "desktop", "desktop.py")
sys.path.insert(0, os.path.join(HERE, "..", "v9", "src"))

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


spec = importlib.util.spec_from_file_location("desktop_low", DESKTOP)
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)
fonte = open(DESKTOP, encoding="utf-8").read()

# ---------------------------------------------------------------- B1
print("\n=== B1: limites e escala do Chromium ===")
args = desktop._chromium_args("/tmp/perfil", (160, 110, 1600, 830),
                              sandbox=True)
check("limite de processos renderer", "--renderer-process-limit=1" in args)
cache = [a for a in args if a.startswith("--disk-cache-size=")]
media = [a for a in args if a.startswith("--media-cache-size=")]
check("cache de disco limitado (<=64 MiB)",
      cache and 0 < int(cache[0].split("=")[1]) <= 64 * 1024 * 1024, cache)
check("cache de midia limitado (<=32 MiB)",
      media and 0 < int(media[0].split("=")[1]) <= 32 * 1024 * 1024, media)
check("escala padrao 1.5", "--force-device-scale-factor=1.5" in args
      and "--window-size=1066,553" in args, args)
args125 = desktop._chromium_args("/tmp/perfil", (0, 0, 1600, 800),
                                 sandbox=True, scale=1.25)
check("escala 1.25 ajusta flag e janela",
      "--force-device-scale-factor=1.25" in args125
      and "--window-size=1280,640" in args125, args125)
check("escala invalida no args volta a 1.5",
      "--force-device-scale-factor=1.5" in desktop._chromium_args(
          "/tmp/p", (0, 0, 1500, 750), sandbox=True, scale=99))
check("NURA_CHROMIUM_SCALE valido",
      desktop._chromium_scale({"NURA_CHROMIUM_SCALE": "1.25"}) == 1.25)
for ruim in ("0.5", "3", "abc", "nan", "inf", ""):
    check("NURA_CHROMIUM_SCALE=%r volta ao padrao" % ruim,
          desktop._chromium_scale({"NURA_CHROMIUM_SCALE": ruim}) == 1.5)

# Etapa A GPU: chave desligada por padrao, args atuais intactos;
# ligada, sai --disable-gpu e entram as flags (paridade nura_gpu).
check("padrao mantem --disable-gpu sem flags de GPU",
      "--disable-gpu" in args
      and not any(f in args for f in desktop._CHROMIUM_GPU_FLAGS), args)
args_gpu = desktop._chromium_args("/tmp/perfil", (160, 110, 1600, 830),
                                  sandbox=True, gpu=True)
check("gpu=True tira --disable-gpu e poe flags",
      "--disable-gpu" not in args_gpu
      and all(f in args_gpu for f in desktop._CHROMIUM_GPU_FLAGS),
      args_gpu)
check("resto dos args igual com/sem GPU",
      [a for a in args_gpu
       if a not in desktop._CHROMIUM_GPU_FLAGS]
      == [a for a in args if a != "--disable-gpu"])
for env, esperado in (({}, False), ({"NURA_CHROMIUM_GPU": "off"}, False),
                      ({"NURA_CHROMIUM_GPU": "auto"}, False),
                      ({"NURA_CHROMIUM_GPU": "on"}, True),
                      ({"NURA_CHROMIUM_GPU": " ON "}, True)):
    check("_chromium_gpu %r = %r" % (env, esperado),
          desktop._chromium_gpu(env) is esperado)
import nura_gpu  # noqa: E402
check("flags desktop == nura_gpu.CHROMIUM_GPU_FLAGS",
      desktop._CHROMIUM_GPU_FLAGS == nura_gpu.CHROMIUM_GPU_FLAGS)
check("chave desktop == nura_gpu.chromium_gpu_enabled",
      all(desktop._chromium_gpu(e)
          == nura_gpu.chromium_gpu_enabled(e)
          for e in ({}, {"NURA_CHROMIUM_GPU": "on"},
                    {"NURA_CHROMIUM_GPU": "off"})))
# Backend explicito ANGLE/GLES-EGL (Freedreno): sem ele o Chromium
# pode cair para GL desktop/Vulkan/SwiftShader e o WebGL fica preto.
# A tupla exata trava ordem e conteudo; Vulkan/SwiftShader fora.
check("flags GPU exatas ANGLE/GLES-EGL sem Vulkan/SwiftShader",
      nura_gpu.CHROMIUM_GPU_FLAGS == ("--use-gl=angle",
                                      "--use-angle=gles-egl",
                                      "--enable-gpu-rasterization",
                                      "--ignore-gpu-blocklist")
      and not any("vulkan" in f or "swiftshader" in f
                  for f in nura_gpu.CHROMIUM_GPU_FLAGS),
      nura_gpu.CHROMIUM_GPU_FLAGS)
check("ANGLE so com gpu=True (padrao sem backend forcado)",
      "--use-gl=angle" in args_gpu
      and "--use-angle=gles-egl" in args_gpu
      and "--use-gl=angle" not in args
      and "--use-angle=gles-egl" not in args)
# Janela de jogo: mesma base, --app=<url> sem URL posicional
# duplicada e com as flags ANGLE quando a chave GPU esta ligada.
args_jogo = desktop._chromium_args(
    "/tmp/perfil-jogo", (0, 46, 1920, 970), sandbox=True, gpu=True,
    url="https://revc.wasm.ltd/", app=True)
check("jogo web usa --app=url com ANGLE e tetos de cache",
      "--app=https://revc.wasm.ltd/" in args_jogo
      and "https://revc.wasm.ltd/" not in args_jogo
      and "--use-angle=gles-egl" in args_jogo
      and "--disk-cache-size=33554432" in args_jogo
      and "--user-data-dir=/tmp/perfil-jogo" in args_jogo,
      args_jogo)
check("navegador padrao segue URL posicional sem --app",
      args[-1] == "https://www.google.com/"
      and not any(a.startswith("--app=") for a in args), args)
for url_ruim in ("", "file:///etc/passwd", "javascript:alert(1)",
                 "--no-sandbox", "https://exemplo.test/ com espaco"):
    try:
        desktop._chromium_args("/tmp/p", (0, 0, 800, 600),
                               sandbox=True, url=url_ruim, app=True)
        url_ok = False
    except ValueError:
        url_ok = True
    check("URL invalida recusada %r" % url_ruim, url_ok)

# ---------------------------------------------------------------- B2
print("\n=== B2: adocao por _NET_WM_PID e teto de erros X ===")
client = object.__new__(desktop.Clients)
client.bad = set()
client.atoms = {b"_NET_WM_WINDOW_TYPE_NORMAL": 999}
props = {
    1: {b"WM_CLASS": b"chromium\0Chromium"},                    # sem PID
    2: {b"WM_CLASS": b"chromium", b"_NET_WM_PID": 42},         # nosso
    3: {b"WM_CLASS": b"chromium", b"_NET_WM_PID": 99},         # alheio
}
client.prop = lambda wid, name: props.get(wid, {}).get(name)
client.rect = lambda wid: (0, 0, 1600, 900) if wid == 1 else (0, 0, 800, 600)
check("PID certo vence janela sem PID maior",
      client.find({1, 2, 3}, 42, allow_unowned=True) == 2)
check("sem PID recusada fora da janela pos-lancamento",
      client.find({1, 3}, 42) is None)
check("sem PID aceita na janela pos-lancamento",
      client.find({1, 3}, 42, allow_unowned=True) == 1)
check("PID alheio nunca adotado",
      client.find({3}, 42, allow_unowned=True) is None)
# Navegador (42) e jogo --app (43) simultaneos: instancia WM_CLASS
# do jogo deriva do host, classe segue chromium; quem separa e o
# PID, mesmo com a janela alheia maior.
props[4] = {b"WM_CLASS": b"revc.wasm.ltd\0chromium",
            b"_NET_WM_PID": 43}
client.rect = lambda wid: (0, 0, 1920, 1000) if wid == 4 \
    else (0, 0, 800, 600)
check("jogo --app adotado pelo proprio PID",
      client.find({2, 4}, 43, allow_unowned=True) == 4)
check("navegador nao adota a janela do jogo maior",
      client.find({2, 4}, 42, allow_unowned=True) == 2)
check("chamadores limitam a janela de adocao",
      "allow_unowned=janela" in fonte and "_launched_at" in fonte)

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    for i in range(500):
        client._note_x_error(1000 + i, 3, 42)
check("conjunto bad com teto", len(client.bad) <= desktop.Clients.MAX_BAD,
      len(client.bad))
linhas = buf.getvalue().strip().splitlines()
check("log de erros X com teto + aviso de supressao",
      len(linhas) == desktop.Clients.MAX_ERROR_LOG + 1
      and "suprimido" in linhas[-1], len(linhas))

# ---------------------------------------------------------------- B3
print("\n=== B3: teto/coalescencia do poll e formato de pixel ===")
check("formato RGB24 depth 24 aceito",
      desktop.X11Backend._check_pixel_format(
          24, (0xFF0000, 0xFF00, 0xFF)) is True)
check("depth 16 recusado",
      desktop.X11Backend._check_pixel_format(
          16, (0xF800, 0x07E0, 0x1F)) is False)
check("mascaras trocadas recusadas",
      desktop.X11Backend._check_pixel_format(
          24, (0xFF, 0xFF00, 0xFF0000)) is False)
check("mascaras ilegiveis nao validam",
      desktop.X11Backend._check_pixel_format(24, None) is False)
backend = object.__new__(desktop.X11Backend)
visual = desktop.XVisual()
visual.red_mask, visual.green_mask, visual.blue_mask = \
    0xFF0000, 0xFF00, 0xFF
backend.visual = ctypes.addressof(visual)
check("mascaras lidas da estrutura Visual",
      backend._visual_masks() == (0xFF0000, 0xFF00, 0xFF))
backend.visual = 2
check("ponteiro invalido nao e lido", backend._visual_masks() is None)


def backend_com_eventos(eventos):
    b = object.__new__(desktop.X11Backend)
    b.dpy, b.desk_h = 1, 1016
    b.desktop_win, b.taskbar_win = 11, 12
    b._ev_buf = (ctypes.c_char * 192)()
    b._finger_down = False
    b._input_grace_until = 0.0    # pos-boot: graca ja vencida
    b.expose_damage = []
    fila = list(eventos)
    b.x11 = Mock()
    b.x11.XPending.side_effect = lambda dpy: len(fila)

    def next_event(dpy, buf):
        tipo, x, y = fila.pop(0)
        ctypes.c_int.from_buffer(buf, 0).value = tipo
        ctypes.c_ulong.from_buffer(buf, 32).value = 11
        ctypes.c_int.from_buffer(buf, 64).value = x
        ctypes.c_int.from_buffer(buf, 68).value = y
    b.x11.XNextEvent.side_effect = next_event
    return b


b = backend_com_eventos([(4, 10, 10)] + [(6, i, i) for i in range(300)]
                        + [(5, 9, 9)])
saida = b.poll()
check("poll drena no maximo o teto por quadro",
      b.x11.XNextEvent.call_count
      == desktop.X11Backend.MAX_EVENTS_PER_POLL,
      b.x11.XNextEvent.call_count)
check("moves coalescidos em um so (o mais recente drenado)",
      [e.type for e in saida] == ["down", "move"]
      and saida[1].x == desktop.X11Backend.MAX_EVENTS_PER_POLL - 2,
      [(e.type, e.x) for e in saida])
# graca de toque no backend X11 (desktop real): ancora no 1o poll,
# descarta tap fantasma enfileirado e libera depois da janela
b = backend_com_eventos([(4, 100, 100), (5, 100, 100)])
b._input_grace_until = None       # como no __init__ real
b._grace_discarded = 0
check("graca padrao 1,5s (env invalida idem, teto 5s)",
      desktop._boot_input_grace_s({}) == 1.5
      and desktop._boot_input_grace_s(
          {"NURA_BOOT_INPUT_GRACE_S": "x"}) == 1.5
      and desktop._boot_input_grace_s(
          {"NURA_BOOT_INPUT_GRACE_S": "99"}) == 5.0)
check("tap enfileirado no boot descartado no 1o poll",
      b.poll() == [] and b._grace_discarded == 2
      and b._finger_down is False)
b._input_grace_until = 0.0        # janela vencida
b2 = backend_com_eventos([(4, 100, 100), (5, 100, 100)])
check("toque apos a graca passa",
      [e.type for e in b2.poll()] == ["down", "up"])
b = backend_com_eventos([(4, 1, 1), (6, 2, 2), (6, 3, 3), (5, 3, 3),
                         (4, 7, 7), (6, 8, 8), (5, 8, 8)])
saida = b.poll()
check("down/up preservados, move coalescido por gesto",
      [(e.type, e.x) for e in saida]
      == [("down", 1), ("move", 3), ("up", 3),
          ("down", 7), ("move", 8), ("up", 8)],
      [(e.type, e.x) for e in saida])

# ---------------------------------------------------------------- B4
print("\n=== B4: Matchbox absoluto, pipe drenado, EOF ===")
with tempfile.TemporaryDirectory() as tmp:
    falso = os.path.join(tmp, "matchbox-keyboard")
    with open(falso, "w") as fh:
        fh.write("#!/bin/sh\n")
    os.chmod(falso, 0o644)
    check("candidato nao executavel recusado",
          desktop._matchbox_bin([falso]) is None)
    os.chmod(falso, 0o755)
    check("candidato absoluto executavel aceito",
          desktop._matchbox_bin([falso]) == falso)
    check("candidato relativo recusado (sem PATH)",
          desktop._matchbox_bin(["matchbox-keyboard"]) is None)
    check("inexistente vira None",
          desktop._matchbox_bin([os.path.join(tmp, "nada")]) is None)
check("main nao resolve matchbox pelo PATH",
      'which("matchbox-keyboard")' not in fonte
      and "kb_bin = _matchbox_bin()" in fonte)


# ChromiumEmbedApp/UnifiedWindowsShell vivem dentro de main():
# extrai as classes (mesmo truque do test_med_desktop.py) para
# exercitar pipe do teclado, janela de jogo e open_web_game.
class _FakeApp(object):
    def __init__(self, shell=None, **kw):
        self.shell = shell
        self.window = None
        self.ctx_data = kw


class _FakeBaseShell(object):
    """Base minima: open_app de instancia nao dedupa (como o real)."""

    def open_app(self, app, **kw):
        win = NS(app=app, app_key=None, minimized=False)
        app.window = win
        self.windows.append(win)
        app.on_open()
        return win

    def close_window(self, win):
        if win in self.windows:
            self.windows.remove(win)
        win.app.on_close()

    def focus_window(self, win):
        if win in self.windows:
            self.windows.remove(win)
            self.windows.append(win)
        self.focus = win

    def pinned_icon(self, key):
        return "pin"

    def make_app(self, key):
        return None


class _FakeProc(object):
    _pid = [5000]

    def __init__(self, argv, **kw):
        _FakeProc._pid[0] += 1
        self.pid = _FakeProc._pid[0]
        self.argv, self.kw = argv, kw
        self.rc = None
        self.stderr = object()

    def poll(self):
        return self.rc


_popens = []


def _fake_popen(argv, **kw):
    proc = _FakeProc(argv, **kw)
    _popens.append(proc)
    return proc


_tree = ast.parse(open(DESKTOP, "rb").read())
_nodes = [n for n in ast.walk(_tree)
          if isinstance(n, ast.ClassDef)
          and n.name in ("ChromiumEmbedApp", "UnifiedWindowsShell")]
assert len(_nodes) == 2
import shutil as _shutil  # noqa: E402
_globais = {
    "os": os, "time": __import__("time"), "shutil": _shutil,
    "nura_window": NS(App=_FakeApp),
    "backend": NS(clients=NS(children=lambda: {11, 12}),
                  repaint=False),
    "kb_bin": None, "closing": [], "closing_profiles": [],
    "DESK_W": 1920, "DESK_H": 1080, "bar_h": 64,
    "BaseShell": _FakeBaseShell,
    "subprocess": NS(Popen=_fake_popen, DEVNULL=-3, PIPE=-1),
    "_chromium_profile": desktop._chromium_profile,
    "_chromium_env": desktop._chromium_env,
    "_chromium_sandbox": desktop._chromium_sandbox,
    "_chromium_scale": desktop._chromium_scale,
    "_chromium_gpu": desktop._chromium_gpu,
    "_chromium_args": desktop._chromium_args,
    "_chromium_url": desktop._chromium_url,
    "_StderrTail": lambda stream: NS(tail=lambda: ""),
    "_terminate_later": lambda proc, closing: closing.append(proc),
    "_reap_closing": lambda closing: None,
    "priority_argv": lambda argv: ["wrapper-prioridade"] + list(argv),
}
exec(compile(ast.Module(body=_nodes, type_ignores=[]), DESKTOP, "exec"),
     _globais)
ChromiumEmbedApp = _globais["ChromiumEmbedApp"]
UnifiedWindowsShell = _globais["UnifiedWindowsShell"]


def app_teclado(conteudo, fechar=True):
    app = object.__new__(ChromiumEmbedApp)
    app.embedded = True
    app.kb_before = set()
    app._xid_bytes = b""
    app._kb_eof = False
    r, w = os.pipe()
    os.set_blocking(r, False)
    if conteudo:
        os.write(w, conteudo)
    if fechar:
        os.close(w)
    app.kb_proc = NS(stdout=os.fdopen(r, "rb", buffering=0))
    return app, (None if fechar else w)


app, _ = app_teclado(b"456")
check("EOF sem newline entrega o XID", app._keyboard_id({456}) == 456)
app, _ = app_teclado(b"lixo")
check("EOF sem XID falha ja (False, sem esperar timeout)",
      app._keyboard_id({456}) is False)
app, w = app_teclado(b"", fechar=False)
check("sem dados e sem EOF aguarda", app._keyboard_id({456}) is None)
os.close(w)
app, _ = app_teclado(b"x" * 10000 + b"\n")
app._drain_kb_stdout()
check("dreno com teto e buffer do XID limitado",
      len(app._xid_bytes) <= 128, len(app._xid_bytes))
check("teclado com stdin/stderr fechados",
      fonte.count("stdin=subprocess.DEVNULL") >= 3
      and "stderr=subprocess.DEVNULL" in fonte)

# ------------------------------------------------------- janela jogo
print("\n=== Janela de jogo: ChromiumEmbedApp parametrizada ===")
padrao = ChromiumEmbedApp(shell=NS())
check("padrao segue navegador comum",
      padrao.title == "Chromium" and padrao.icon == "globe"
      and padrao.url == "https://www.google.com/"
      and padrao.app_mode is False
      and padrao.start_maximized is False
      and padrao.priority is False)
try:
    ChromiumEmbedApp(shell=NS(), url="file:///etc/passwd", app=True)
    url_ok = False
except ValueError:
    url_ok = True
check("janela de jogo recusa URL nao-http", url_ok)

exits = []
jogo = ChromiumEmbedApp(
    shell=NS(notify=lambda *a, **kw: None),
    url="https://revc.wasm.ltd/", title="GTA Vice City (reVC web)",
    icon="gamepad", app=True, maximized=True,
    on_exit=lambda: exits.append(1), priority=True)
check("parametros do jogo guardados",
      jogo.title.startswith("GTA") and jogo.icon == "gamepad"
      and jogo.app_mode is True and jogo.start_maximized is True
      and jogo.priority is True)


class _FakeWindow(object):
    def __init__(self):
        self.x, self.y, self.w, self.h = 200, 90, 1600, 880
        self.maximized = False
        self._saved_rect = None

    def toggle_maximize(self):
        self._saved_rect = (self.x, self.y, self.w, self.h)
        self.x, self.y, self.w, self.h = 0, 0, 1920, 1016
        self.maximized = True

    def content_rect(self):
        return (self.x, self.y + 46, self.w, self.h - 46)


jogo.window = _FakeWindow()
with tempfile.TemporaryDirectory() as tmp:
    os.chmod(tmp, 0o700)
    env_antigo = {k: os.environ.get(k) for k in
                  ("NURA_CHROMIUM_GPU", "XDG_RUNTIME_DIR")}
    os.environ["NURA_CHROMIUM_GPU"] = "on"
    os.environ["XDG_RUNTIME_DIR"] = tmp
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            jogo.on_open()
    finally:
        for k, v in env_antigo.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    proc = _popens[-1]
    check("jogo sobe --app maximizado com ANGLE e prioridade",
          proc.argv[0] == "wrapper-prioridade"
          and "--app=https://revc.wasm.ltd/" in proc.argv
          and "--use-gl=angle" in proc.argv
          and "--use-angle=gles-egl" in proc.argv
          and "--disable-gpu" not in proc.argv
          and jogo.window.maximized
          and jogo.window._saved_rect == (160, 60, 1600, 880),
          proc.argv)
    perfil = jogo._profile
    check("perfil descartavel proprio (HOME=perfil, fora do overlay)",
          perfil.startswith(tmp)
          and proc.kw["env"]["HOME"] == perfil
          and ("--user-data-dir=" + perfil) in proc.argv,
          perfil)
    proc.rc = 0
    jogo.on_close()
    jogo.on_close()          # segunda vez: nada de novo
    check("fechar apaga perfil e chama on_exit uma vez",
          exits == [1] and not os.path.exists(perfil)
          and _globais["closing"].count(proc) == 1)

# open_web_game: sem dedup, falha sem disparar on_exit
print("\n=== open_web_game sem dedup ===")


class _FakeEmbedApp(object):
    criados = []

    def __init__(self, shell=None, **kw):
        self.shell, self.kw = shell, kw
        self.window = None
        self._on_exit = kw.get("on_exit")
        self.proc = None if "falha" in kw.get("url", "") \
            else NS(pid=6000 + len(_FakeEmbedApp.criados))
        _FakeEmbedApp.criados.append(self)

    def on_open(self):
        pass

    def on_close(self):
        if callable(self._on_exit):
            self._on_exit()


_globais["ChromiumEmbedApp"] = _FakeEmbedApp
sh = object.__new__(UnifiedWindowsShell)
existente = NS(app=NS(), app_key="chromium", minimized=False)
sh.windows, sh.focus, sh.dirty = [existente], existente, False
w1 = sh.open_web_game("https://revc.wasm.ltd/", title="Vice City",
                      priority=True, on_exit=lambda: None)
w2 = sh.open_web_game("https://revc.wasm.ltd/", title="Vice City")
check("cada jogo abre janela nova (sem dedup c/ navegador)",
      w1 is not None and w2 is not None and w1 is not w2
      and w1.app is not w2.app and len(sh.windows) == 3
      and w1.app_key is None and w2.app_key is None)
check("open_web_game parametriza app/maximized/icone/prioridade",
      w1.app.kw["app"] is True and w1.app.kw["maximized"] is True
      and w1.app.kw["icon"] == "gamepad"
      and w1.app.kw["title"] == "Vice City"
      and w1.app.kw["priority"] is True
      and w2.app.kw["priority"] is False, w1.app.kw)
saidas = []
w_falha = sh.open_web_game("https://falha.exemplo.test/",
                           on_exit=lambda: saidas.append(1))
check("Chromium que nem subiu: None, janela fechada, sem on_exit",
      w_falha is None and len(sh.windows) == 3 and saidas == [])
_globais["ChromiumEmbedApp"] = ChromiumEmbedApp

# ---------------------------------------------------------------- B5
print("\n=== B5: stderr limitado e backoff do on_tick ===")
r, w = os.pipe()
tail = desktop._StderrTail(os.fdopen(r, "rb", buffering=0), limit=1024)
os.write(w, b"INICIO" + b"y" * 5000 + b"FIM")
os.close(w)
tail._thread.join(timeout=5)
check("cauda de stderr limitada e com o fim do log",
      len(tail._buf) <= 1024 and tail.tail().endswith("FIM")
      and "INICIO" not in tail.tail())
check("Chromium sem stdin/stdout herdados, stderr em pipe drenado",
      "stdout=subprocess.DEVNULL" in fonte
      and "stderr=subprocess.PIPE" in fonte
      and "_StderrTail(self.proc.stderr)" in fonte)


def extract_shell(tree_dir):
    caminho = os.path.join(tree_dir, "nura_shell.py")
    tree = ast.parse(open(caminho, "rb").read())
    nodes = [n for n in ast.walk(tree)
             if isinstance(n, ast.ClassDef) and n.name == "NuraShell"]
    assert len(nodes) == 1
    agora = [10000.0]
    fake_time = NS(time=lambda: agora[0], monotonic=lambda: agora[0],
                   localtime=lambda *a: None, sleep=lambda s: None)
    globais = {"time": fake_time, "DESK_W": 1920, "DESK_H": 1080, "os": os}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), caminho,
                 "exec"), globais)
    return globais["NuraShell"], agora


for rotulo, tree_dir in (("v9/src", os.path.join(HERE, "..", "v9", "src")),):
    Shell, agora = extract_shell(tree_dir)
    sh = object.__new__(Shell)
    chamadas = [0]

    def quebrado(dt):
        chamadas[0] += 1
        raise RuntimeError("tick quebrado")

    win = NS(app=NS(title="Teste"), x=0, y=0, w=100, h=100,
             on_tick=quebrado)
    sh.__dict__.update(
        windows=[win], notices=[], reader=None, dirty=False,
        bench_timings=None, bench_draw=None, surface=None, frames=0,
        fps=0.0, _last_present_at=None, last_frame=agora[0],
        _monitor_at=agora[0], monitor={}, sysinfo=None,
        render=lambda: None)
    sh.fb = NS(supports_damage=True,
               present=lambda *a, **kw: None)
    sh.update_monitor = lambda: False
    with contextlib.redirect_stdout(io.StringIO()):
        for _ in range(20):
            sh.tick()
    check("%s: 3 falhas toleradas, 4a entra em backoff" % rotulo,
          chamadas[0] == 4, chamadas[0])
    agora[0] += 0.6
    with contextlib.redirect_stdout(io.StringIO()):
        sh.tick()
        sh.tick()
    check("%s: apos 0,5 s tenta de novo e dobra o atraso" % rotulo,
          chamadas[0] == 5, chamadas[0])
    agora[0] += 0.6     # atraso agora e 1,0 s: ainda em backoff
    with contextlib.redirect_stdout(io.StringIO()):
        sh.tick()
    check("%s: backoff de 1 s respeitado" % rotulo, chamadas[0] == 5)
    win.on_tick = lambda dt: False
    agora[0] += 1.0
    sh.tick()
    check("%s: sucesso zera o backoff" % rotulo,
          not getattr(sh, "_on_tick_backoff", {}))
    win.on_tick = quebrado
    with contextlib.redirect_stdout(io.StringIO()):
        sh.tick()
    check("%s: falha apos recuperar e tentada na hora" % rotulo,
          chamadas[0] == 6, chamadas[0])

print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                else "FALHAS (%d): %s" % (len(falhas), falhas)))
sys.exit(1 if falhas else 0)

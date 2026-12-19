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


# ChromiumEmbedApp vive dentro de main(): extrai a classe (mesmo
# truque do test_med_desktop.py) so para exercitar o pipe do teclado.
_tree = ast.parse(open(DESKTOP, "rb").read())
_nodes = [n for n in ast.walk(_tree)
          if isinstance(n, ast.ClassDef) and n.name == "ChromiumEmbedApp"]
assert len(_nodes) == 1
_globais = {"os": os, "time": __import__("time"),
            "nura_window": NS(App=object), "backend": NS(),
            "kb_bin": "/usr/bin/matchbox-keyboard", "closing": [],
            "DESK_W": 1920, "DESK_H": 1080, "bar_h": 64}
exec(compile(ast.Module(body=_nodes, type_ignores=[]), DESKTOP, "exec"),
     _globais)
ChromiumEmbedApp = _globais["ChromiumEmbedApp"]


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

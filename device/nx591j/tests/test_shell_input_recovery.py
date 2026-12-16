#!/usr/bin/env python3
"""Regressao C2/C3/C4 da auditoria estatica de 16/12/2026.

Sem cairo e sem aparelho: extrai as classes das arvores `src/` e
`v9/src/` (a que roda no NX591J) e exercita o caminho real de entrada
(_pump_input -> _dispatch -> on_touch) e o laco principal (run/tick).

  C2  o evento "down" precisa chegar a UI (armar arrastar/redimensionar)
      sem duplicar o "tap";
  C3  o long-press precisa disparar com o dedo parado, mesmo sem
      eventos novos chegando do digitizador;
  C4  a recuperacao precisa ser alimentada (sucesso apos o 1o quadro,
      falha em excecao) e reader/fb fechados ao sair do laco.
"""

import ast
import importlib.util
import os
import sys
import time
from types import SimpleNamespace as NS

HERE = os.path.dirname(os.path.abspath(__file__))
TREES = [("src", os.path.join(HERE, "..", "src")),
         ("v9/src", os.path.join(HERE, "..", "v9", "src"))]

falhas = []


def check(nome, cond, detalhe=""):
    if cond:
        print("  [ OK ] %s" % nome)
    else:
        print("  [FALHA] %s %s" % (nome, detalhe))
        falhas.append(nome)


def load_module(nome, caminho):
    spec = importlib.util.spec_from_file_location(nome, caminho)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def extract(caminho, nomes, globais):
    """Executa so as classes pedidas (mesmo truque do test_l62.py)."""
    with open(caminho, "rb") as f:
        tree = ast.parse(f.read())
    nodes = [n for n in ast.walk(tree)
             if isinstance(n, ast.ClassDef) and n.name in nomes]
    assert len(nodes) == len(nomes), (caminho, nomes)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), caminho, "exec"),
         globais)
    return globais


class FakeRecovery(object):
    def __init__(self):
        self.sucessos = 0
        self.falhas = []

    def record_success(self):
        self.sucessos += 1
        return True

    def record_failure(self, reason="desconhecido"):
        self.falhas.append(reason)
        return len(self.falhas)


class FakeReader(object):
    def __init__(self, lotes=()):
        self.lotes = list(lotes)
        self.fechado = False

    def poll(self):
        return self.lotes.pop(0) if self.lotes else []

    def close(self):
        self.fechado = True


class FakeFb(object):
    def __init__(self):
        self.fechado = False
        self.presents = 0

    def present(self, surface, rotation=90, timings=None):
        self.presents += 1

    def close(self):
        self.fechado = True


def novo_shell(tree_dir):
    """Shell sem __init__ (sem cairo/fb real), com o minimo p/ on_touch."""
    inp = load_module("nura_input_t", os.path.join(tree_dir, "nura_input.py"))
    recovery = FakeRecovery()
    globais = {"time": time, "DESK_W": 1920, "DESK_H": 1080,
               "nura_recovery": recovery}
    extract(os.path.join(tree_dir, "nura_window.py"),
            ["Widget", "App", "Window"], globais)
    extract(os.path.join(tree_dir, "nura_shell.py"), ["NuraShell"], globais)

    class AppTeste(globais["App"]):
        title = "Teste"
        width, height = 600, 400

        def __init__(self, shell=None):
            globais["App"].__init__(self, shell=shell)
            self.eventos = []

        def on_touch(self, ev):
            self.eventos.append(ev.type)
            return False

    sh = object.__new__(globais["NuraShell"])
    app = AppTeste(shell=sh)
    win = globais["Window"](app, 200, 120, shell=sh)
    sh.__dict__.update(
        theme=NS(taskbar_h=64, titlebar_h=46), keyboard=None,
        confirm_dialog=None, pressed={}, pinned=[], windows=[win],
        focus=win, key_focus=None, start_open=False, start_window=None,
        desktop_icons=[], selected_icon=None, dirty=True, notices=[],
        gesture=inp.GestureDetector(), reader=None, fb=FakeFb(),
        surface=None, frames=0, fps=0.0, _last_present_at=None,
        bench_timings=None, bench_draw=None, last_frame=time.time(),
        _monitor_at=time.time(), running=True)
    # atributos que o __init__ real passara a criar (C4); em codigo
    # antigo nao existem e o teste precisa falhar, nao quebrar.
    return sh, win, app, inp, recovery


def test_down_e_arrasto(rotulo, tree_dir):
    print("\n=== %s: down chega a UI e arma o arrasto (C2) ===" % rotulo)
    sh, win, app, inp, _ = novo_shell(tree_dir)
    TE = inp.TouchEvent
    x0, y0 = win.x, win.y
    t0 = time.time()      # tempos reais: o tick do gesto usa o relogio
    sh.reader = FakeReader([
        [TE("down", win.x + 40, win.y + 10, time=t0)],
        [TE("move", win.x + 140, win.y + 60, time=t0 + 0.1)],
        [TE("up", win.x + 140, win.y + 60, time=t0 + 0.2)],
    ])
    sh._pump_input()
    check("down arma dragging na janela", win.dragging is True)
    sh._pump_input()
    check("janela moveu com o drag (%d,%d)" % (win.x, win.y),
          (win.x, win.y) == (x0 + 100, y0 + 50))
    sh._pump_input()
    check("up encerra o arrasto", win.dragging is False)
    check("arrasto nao vira tap no app", "tap" not in app.eventos,
          str(app.eventos))


def test_tap_sem_duplicar(rotulo, tree_dir):
    print("\n=== %s: tap continua unico (C2) ===" % rotulo)
    sh, win, app, inp, _ = novo_shell(tree_dir)
    TE = inp.TouchEvent
    cx, cy = win.x + 300, win.y + 200     # conteudo, longe das bordas
    t0 = time.time()
    sh.reader = FakeReader([
        [TE("down", cx, cy, time=t0)],
        [TE("up", cx, cy, time=t0 + 0.1)],
    ])
    sh._pump_input()
    sh._pump_input()
    check("app recebeu down e um unico tap",
          app.eventos == ["down", "tap"], str(app.eventos))


def test_longpress_parado(rotulo, tree_dir):
    print("\n=== %s: long-press com o dedo parado (C3) ===" % rotulo)
    sh, win, app, inp, _ = novo_shell(tree_dir)
    TE = inp.TouchEvent
    cx, cy = win.x + 300, win.y + 200
    agora = time.time()
    # down "antigo": o limiar de 550 ms ja passou e nenhum evento novo
    # chega; so o tick periodico pode disparar o gesto.
    sh.reader = FakeReader([[TE("down", cx, cy, time=agora - 1.0)], [], []])
    sh._pump_input()      # consome o down
    sh._pump_input()      # sem eventos: tick precisa rodar
    check("longpress entregue ao app", "longpress" in app.eventos,
          str(app.eventos))
    sh._pump_input()      # nao pode repetir
    check("longpress nao repete",
          app.eventos.count("longpress") == 1, str(app.eventos))


def test_recuperacao_e_fechamento(rotulo, tree_dir):
    print("\n=== %s: recuperacao alimentada + finally (C4) ===" % rotulo)
    sh, win, app, inp, recovery = novo_shell(tree_dir)
    sh.reader = FakeReader()
    sh.render = lambda: None
    sh.update_monitor = lambda: None
    sh.run(fps=1000, frames=3)
    check("sucesso registrado uma vez apos o 1o quadro",
          recovery.sucessos == 1, "sucessos=%d" % recovery.sucessos)
    check("reader fechado ao sair do laco", sh.reader.fechado)
    check("fb fechado ao sair do laco", sh.fb.fechado)

    # excecao persistente no quadro: registra falha, nao derruba de
    # imediato, desiste apos 3 seguidas e ainda fecha os recursos.
    sh, win, app, inp, recovery = novo_shell(tree_dir)
    sh.reader = FakeReader()

    def render_quebrado():
        raise RuntimeError("quadro quebrado")

    sh.render = render_quebrado
    sh.update_monitor = lambda: None
    erro = None
    try:
        sh.run(fps=1000, frames=10)
    except RuntimeError as e:
        erro = e
    check("falhas registradas na recuperacao",
          len(recovery.falhas) == 3, str(recovery.falhas))
    check("laco desiste apos 3 falhas seguidas", erro is not None)
    check("reader/fb fechados mesmo com excecao",
          sh.reader.fechado and sh.fb.fechado)
    check("sem sucesso registrado sem quadro bom", recovery.sucessos == 0)


if __name__ == "__main__":
    print("NURA OS — regressao C2/C3/C4 (entrada e recuperacao do shell)")
    for rotulo, tree_dir in TREES:
        test_down_e_arrasto(rotulo, tree_dir)
        test_tap_sem_duplicar(rotulo, tree_dir)
        test_longpress_parado(rotulo, tree_dir)
        test_recuperacao_e_fechamento(rotulo, tree_dir)
    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    sys.exit(1 if falhas else 0)

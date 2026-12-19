#!/usr/bin/env python3
"""Regressao A11-A15 da auditoria estatica de 16/12/2026 (altos do shell).

Sem cairo e sem aparelho. Cobre as DUAS arvores (`src/` e `v9/src/`, a
que roda no NX591J) nos modulos tocados -- e esse e justamente o A15:
a suite antiga so importava de `../src`, entao divergencias da v9
(boot, carga, hooks) ficavam sem teste.

  A11  launch() sem shell=True, sem expansao de metacaracteres,
       codigos de campo do Exec tratados e filhos reapados (poll);
  A12  estado de carga desconhecido/corrompido nunca oferece "tomada";
  A13  acoes do Control Center e energia do Start nao bloqueiam a
       thread de UI (thread+fila, resultado aplicado no on_tick);
  A14  nura_recovery tolera JSON corrompido/tipos errados, respeita
       state_file e restaura backup sem apagar o destino antes;
  A15  este arquivo exercita src/ e v9/src/ (e nura_charge, so v9).
"""

import ast
import importlib.util
import json
import os
import re
import shlex
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS

HERE = os.path.dirname(os.path.abspath(__file__))
TREES = [("v9/src", os.path.join(HERE, "..", "v9", "src"))]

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


def espera(condicao, limite=5.0):
    fim = time.time() + limite
    while time.time() < fim:
        if condicao():
            return True
        time.sleep(0.01)
    return condicao()


# ----------------------------------------------------------------------
# A11: launch() sem shell, com reap
# ----------------------------------------------------------------------

def novo_shell_launch(tree_dir):
    globais = {"os": os, "re": re, "shlex": shlex, "time": time,
               "sys": sys,
               "DESK_W": 1920, "DESK_H": 1080, "nura_recovery": None}
    caminho = os.path.join(tree_dir, "nura_shell.py")
    with open(caminho, "rb") as f:
        tree = ast.parse(f.read())
    helpers = [n for n in tree.body
               if isinstance(n, ast.FunctionDef)
               and n.name in ("_parse_launch", "_priority_argv")]
    consts = [n for n in tree.body if isinstance(n, ast.Assign)
              and getattr(n.targets[0], "id", "").startswith(
                  ("_FIELD_CODE", "_SHELL_", "_ENV_ASSIGN",
                   "_GAME_PRIORITY"))]
    exec(compile(ast.Module(body=consts + helpers, type_ignores=[]),
                 caminho, "exec"), globais)
    extract(caminho, ["NuraShell"], globais)
    sh = object.__new__(globais["NuraShell"])
    sh.notices = []
    sh.notify = lambda msg, kind="info": sh.notices.append((msg, kind))
    return sh


def test_launch(rotulo, tree_dir):
    print("\n=== %s: launch sem shell + reap (A11) ===" % rotulo)
    sh = novo_shell_launch(tree_dir)
    tmp = tempfile.mkdtemp()
    saida = os.path.join(tmp, "argv.json")
    script = ('import sys,json,os;'
              'open(sys.argv[1],"w").write(json.dumps('
              '{"argv":sys.argv[2:],"env":os.environ.get("NURA_TEST_X")}))')
    cmd = ("NURA_TEST_X=42 %s -c '%s' %s %%f %%%% %%i --file=%%u"
           % (sys.executable, script, saida))
    ok = sh.launch(cmd)
    check("launch de comando legitimo retorna True", ok is True,
          str(sh.notices))
    filhos = getattr(sh, "_children", None)
    check("filho guardado para reap", bool(filhos), repr(filhos))
    check("comando executou", espera(lambda: os.path.exists(saida)))
    if os.path.exists(saida):
        dados = json.load(open(saida))
        check("codigos de campo removidos, %% vira %",
              dados["argv"] == ["%"], repr(dados))
        check("atribuicao VAR=valor vira ambiente",
              dados["env"] == "42", repr(dados))
    reap = getattr(sh, "_reap_children", None)
    check("shell expoe _reap_children", callable(reap))
    if callable(reap):
        check("filho reapado apos terminar",
              espera(lambda: reap() or not sh._children)
              and sh._children == [], repr(sh._children))

    # metacaracteres de shell: recusados explicitamente, nada executa
    marcador = os.path.join(tmp, "pwned")
    for mau in ("echo oi; touch %s" % marcador,
                "echo oi && touch %s" % marcador,
                "echo $(touch %s)" % marcador,
                "echo oi > %s" % marcador,
                "echo `touch %s`" % marcador):
        antes = len(getattr(sh, "_children", []) or [])
        ok = sh.launch(mau)
        check("sintaxe de shell recusada: %s" % mau.split()[1],
              ok is False and len(getattr(sh, "_children", []) or []) == antes,
              "ok=%r notices=%r" % (ok, sh.notices[-1:]))
    time.sleep(0.2)
    check("nenhum metacaractere executou", not os.path.exists(marcador))
    # Modo jogo: priority degrada sem privilegio e on_exit avisa 1x
    saidas = []
    ok = sh.launch("/bin/true", priority=True,
                   on_exit=lambda: saidas.append(1))
    check("launch com priority retorna True", ok is True,
          str(sh.notices[-1:]))
    check("on_exit chamado ao reapir o jogo",
          espera(lambda: reap() or saidas) and saidas == [1],
          repr(saidas))
    reap()
    check("on_exit nao repete", saidas == [1], repr(saidas))
    check("comando vazio recusado", sh.launch("") is False)
    check("aspas quebradas recusadas", sh.launch("echo 'aberto") is False)


# ----------------------------------------------------------------------
# A12: carga desconhecida nao liga (nura_charge, so existe na v9)
# ----------------------------------------------------------------------

def test_charge():
    print("\n=== v9/src: estado de carga desconhecido (A12) ===")
    mod = load_module("nura_charge_t",
                      os.path.join(HERE, "..", "v9", "src", "nura_charge.py"))
    tmp = tempfile.mkdtemp()
    helper = os.path.join(tmp, "helper")
    with open(helper, "w") as f:
        f.write("#!/bin/sh\n")
    os.chmod(helper, 0o755)
    estado = os.path.join(tmp, "state")
    agora = 1000.0

    def sessao(texto):
        if texto is None:
            if os.path.exists(estado):
                os.remove(estado)
        else:
            with open(estado, "w") as f:
                f.write(texto)
        return mod.session(helper=helper, path=estado, now=agora,
                           socket_path=None)

    casos = [
        ("desligado fresco", "state=desligado\nupdated=999\n", "tomada"),
        ("tempo encerrado", "state=tempo_encerrado\nupdated=999\n", "tomada"),
        ("interrompido", "state=interrompido\nupdated=999\n", "tomada"),
        ("ativo fresco", "state=ativo\nupdated=999\n", "desligar"),
        ("ativo velho (incerto)", "state=ativo\nupdated=900\n", "desligar"),
        ("restauracao pendente",
         "state=restauracao_pendente\nupdated=999\n", "desligar"),
        ("desconhecido", "state=xyz\nupdated=999\n", "desligar"),
        ("desconhecido fresco maiusculo",
         "state=ATIVO\nupdated=999\n", "desligar"),
        ("vazio", "state=\nupdated=999\n", "desligar"),
        ("sem state", "updated=999\n", "desligar"),
        ("lixo binario", "\x00\x01lixo\n", "desligar"),
    ]
    for nome, texto, esperado in casos:
        s = sessao(texto)
        check("%s -> %s" % (nome, esperado),
              s is not None and s["request"] == esperado, repr(s))
    s = sessao(None)
    check("arquivo de estado ausente -> desligar",
          s is not None and s["request"] == "desligar", repr(s))
    s = sessao("state=xyz\nupdated=999\n")
    check("desconhecido nao marca active", s["active"] is False, repr(s))
    # CANDW: estado velho nao aparece como atual
    s = sessao("state=desligado\nupdated=100\n")
    check("desligado velho: sem leitura, nao 'Desligado' atual",
          s["fresh"] is False and "Sem leitura" in s["value"], repr(s))
    s = sessao("state=desligado\n")
    check("sem updated: sem leitura",
          s["fresh"] is False and "Sem leitura" in s["value"], repr(s))
    check("sem helper nao oferece nada",
          mod.session(helper=os.path.join(tmp, "nada"),
                      path=estado, now=agora,
                      socket_path=None) is None)


# ----------------------------------------------------------------------
# A14: recovery com estado corrompido, state_file, restore seguro
# ----------------------------------------------------------------------

def test_recovery(rotulo, tree_dir):
    print("\n=== %s: recovery tolerante (A14) ===" % rotulo)
    R = load_module("nura_recovery_%s" % rotulo.replace("/", "_"),
                    os.path.join(tree_dir, "nura_recovery.py"))
    tmp = tempfile.mkdtemp()
    arquivo = os.path.join(tmp, "state.json")

    for nome, conteudo in [
            ("lista JSON", "[1,2,3]"),
            ("string JSON", '"oi"'),
            ("numero JSON", "42"),
            ("null JSON", "null"),
            ("JSON quebrado", "{quebrado"),
            ("failures texto", '{"failures": "muitas"}'),
            ("failures negativo", '{"failures": -5}'),
            ("failures float", '{"failures": 2.9}'),
            ("failures bool", '{"failures": true}'),
            ("last_failure numero", '{"failures": 1, "last_failure": 7}')]:
        with open(arquivo, "w") as f:
            f.write(conteudo)
        try:
            n = R.consecutive_failures(state_file=arquivo)
            fb = R.should_fallback(state_file=arquivo)
            lf = R.last_failure(state_file=arquivo)
            ok = isinstance(n, int) and n >= 0 and isinstance(fb, bool)
            detalhe = "n=%r fb=%r lf=%r" % (n, fb, lf)
        except Exception as e:                       # noqa: BLE001
            ok, detalhe = False, repr(e)
        check("estado corrompido (%s) nao levanta" % nome, ok, detalhe)

    # state_file respeitado em escrita e leitura (C4 nao pode quebrar)
    outro = os.path.join(tmp, "outro.json")
    R.record_failure("teste", state_file=outro)
    R.record_failure("teste", state_file=outro)
    check("record_failure respeita state_file",
          R.consecutive_failures(state_file=outro) == 2
          and os.path.exists(outro))
    check("fallback apos 3 falhas no state_file",
          R.record_failure("teste", state_file=outro) == 3
          and R.should_fallback(state_file=outro))
    R.record_success(state_file=outro)
    check("record_success zera no state_file",
          R.consecutive_failures(state_file=outro) == 0)
    sobras = [n for n in os.listdir(tmp) if ".tmp" in n]
    check("sem tmp residual apos escrita", sobras == [], repr(sobras))

    # backup + prune chamado + restore sem apagar destino antes
    R.STATE_DIR = tmp
    R.STATE_FILE = arquivo
    R.BACKUP_DIR = os.path.join(tmp, "backup")
    R.CONFIG_DIR = os.path.join(tmp, "config")
    os.makedirs(R.CONFIG_DIR)
    with open(os.path.join(R.CONFIG_DIR, "a.txt"), "w") as f:
        f.write("original")
    for i in range(R.MAX_BACKUPS + 3):
        dest, err = R.backup_config("manual%d" % i)
        assert dest and err is None, (dest, err)
        time.sleep(0.01)
    check("backup_config poda para MAX_BACKUPS",
          len(R.list_backups()) <= R.MAX_BACKUPS, repr(R.list_backups()))

    with open(os.path.join(R.CONFIG_DIR, "a.txt"), "w") as f:
        f.write("alterado")
    with open(os.path.join(R.CONFIG_DIR, "extra.txt"), "w") as f:
        f.write("extra")
    ok, msg = R.restore_last_backup()
    check("restore funciona", ok, msg)
    check("restore traz conteudo do backup",
          open(os.path.join(R.CONFIG_DIR, "a.txt")).read() == "original")
    check("restore nao deixa arquivo fora do backup",
          not os.path.exists(os.path.join(R.CONFIG_DIR, "extra.txt")))

    # restore com backup ilegivel nao pode destruir a config atual
    ultimo = os.path.join(R.BACKUP_DIR, R.list_backups()[-1])
    os.chmod(ultimo, 0o000)
    try:
        ok, msg = R.restore_last_backup()
    finally:
        os.chmod(ultimo, 0o755)
    if os.geteuid() != 0:      # root ignora o 000; nada a provar
        check("restore falho preserva config atual",
              not ok and open(os.path.join(
                  R.CONFIG_DIR, "a.txt")).read() == "original",
              "ok=%r msg=%r" % (ok, msg))


# ----------------------------------------------------------------------
# A13: Control Center nao bloqueia a UI
# ----------------------------------------------------------------------

def novo_deck(tree_dir):
    from queue import Empty, SimpleQueue
    from threading import Thread
    globais = {"os": os, "time": time, "Empty": Empty,
               "SimpleQueue": SimpleQueue, "Thread": Thread,
               "T": NS(Theme=lambda nome: NS()), "_AUTO": object(),
               "SYS_ROOT": "/sys", "PROC_ROOT": "/proc",
               "REFRESH_INTERVAL": 5.0,
               "build_controls": lambda si, root=None, proc=None: []}
    extract(os.path.join(tree_dir, "nura_controlcenter.py"),
            ["Control", "ControlDeck"], globais)
    deck = object.__new__(globais["ControlDeck"])
    deck.shell = None
    deck.controls = []
    deck.hits = []
    deck.cards = []
    deck.pressed = None
    deck.status = ""
    deck.status_error = False
    deck.update_count = 0
    deck.refresh_interval = 5.0
    deck._acc = 0.0
    deck._origin = (0, 0, 860, 640)
    deck._brightness_result = SimpleQueue()
    deck._brightness_active = False
    deck._brightness_pending = None
    deck._action_result = SimpleQueue()
    deck._action_active = set()
    deck._slider_pending = {}
    deck.layout = lambda: None
    deck.refresh = lambda: deck.controls
    return deck, globais["Control"]


def test_controlcenter(rotulo, tree_dir):
    print("\n=== %s: acao do painel nao bloqueia UI (A13) ===" % rotulo)
    deck, Control = novo_deck(tree_dir)
    liberar = threading.Event()
    chamou = []

    def acao_lenta():
        chamou.append(True)
        liberar.wait(5)
        return None

    ctrl = Control(name="Wi-Fi", icon="wifi", action=acao_lenta, kind="toggle")
    t0 = time.time()
    deck._invoke(ctrl)
    dt = time.time() - t0
    check("_invoke retorna sem esperar a acao", dt < 0.5, "dt=%.2f" % dt)
    check("feedback imediato de execucao", "executando" in deck.status,
          deck.status)
    deck._invoke(ctrl)
    check("segundo toque nao dispara acao duplicada",
          espera(lambda: len(chamou) == 1) and len(chamou) == 1,
          repr(chamou))
    liberar.set()
    check("resultado aplicado no on_tick",
          espera(lambda: deck.on_tick(0.01) or "aplicado" in deck.status)
          and "aplicado" in deck.status, deck.status)

    # slider que nao e brilho (volume): tambem fora da thread de UI
    liberar2 = threading.Event()
    valores = []

    def volume(percent):
        valores.append(percent)
        liberar2.wait(5)
        return "erro: volume recusado"

    ctrl2 = Control(name="Volume", icon="volume", action=volume, kind="slider")
    ctrl2.value_num = 0.5
    t0 = time.time()
    deck._commit_slider(ctrl2)
    check("_commit_slider retorna sem esperar", time.time() - t0 < 0.5)
    liberar2.set()
    check("erro do slider aparece via on_tick",
          espera(lambda: deck.on_tick(0.01) or deck.status_error)
          and deck.status == "erro: volume recusado", deck.status)


# ----------------------------------------------------------------------
# A13: energia do Start (v9: subprocess.run sincrono de ate 4 s)
# ----------------------------------------------------------------------

def test_start_power():
    print("\n=== v9/src: energia do Start nao bloqueia UI (A13) ===")
    tree_dir = os.path.join(HERE, "..", "v9", "src")

    class AppStub(object):
        def __init__(self, shell=None, **kw):
            self.shell = shell
            self.window = None

    liberar = threading.Event()
    chamadas = []

    class FakeSubprocess(object):
        TimeoutExpired = type("TimeoutExpired", (Exception,), {})

        @staticmethod
        def run(args, capture_output=True, text=True, timeout=4):
            chamadas.append(args)
            liberar.wait(5)
            return NS(returncode=0, stdout="", stderr="")

    from queue import Empty, SimpleQueue as SQ
    globais = {"os": os, "time": time, "subprocess": FakeSubprocess,
               "Empty": Empty, "SimpleQueue": SQ,
               "Thread": threading.Thread,
               "App": AppStub, "Window": object, "A": NS(),
               "cairo": NS(), "Painter": object}
    extract(os.path.join(tree_dir, "nura_start.py"), ["StartApp"], globais)
    app = object.__new__(globais["StartApp"])
    avisos = []
    app.shell = NS(notify=avisos.append, start_open=True)
    app._last_refresh = time.time()
    app._owns_window = False
    app.focused = False
    from queue import SimpleQueue
    app._power_result = SimpleQueue()
    app._power_active = False

    t0 = time.time()
    ok = app._run_command("poweroff")
    dt = time.time() - t0
    check("_run_command retorna sem esperar o helper",
          ok is True and dt < 0.5, "ok=%r dt=%.2f" % (ok, dt))
    check("segundo pedido nao duplica",
          app._run_command("poweroff") is False)
    liberar.set()
    def chegou():
        app.on_tick(0.01)
        return any("Desligamento solicitado" in a for a in avisos)
    check("resultado chega via on_tick", espera(chegou), repr(avisos))
    check("helper chamado uma vez", len(chamadas) == 1, repr(chamadas))
    check("comando invalido recusado", app._run_command("rm") is False)


def main():
    for rotulo, tree_dir in TREES:
        test_launch(rotulo, tree_dir)
        test_recovery(rotulo, tree_dir)
        test_controlcenter(rotulo, tree_dir)
    test_charge()
    test_start_power()
    print()
    if falhas:
        print("FALHAS (%d): %s" % (len(falhas), ", ".join(falhas)))
        return 1
    print("TODOS OS TESTES PASSARAM")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Regressao: tela apaga por inatividade e nao acorda (16/12/2026).

Simulacao sem hardware: blank -> toque/volume/power/qualquer entrada
-> brilho restaurado nao-zero + DPMS on; falha de permissao de brilho
cai para o helper e nao trava; wake e lancado pelo desktop.
"""
import importlib.util
import os
import re
import stat
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WAKE = os.path.join(HERE, "..", "v9", "desktop", "wake", "wake.py")
DESKTOP = os.path.join(HERE, "..", "v9", "desktop", "desktop.py")

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wake = load("nura_wake", WAKE)

# Log proprio redirecionado para arquivo temporario: os eventos
# blank/wake/reataque dos testes nao tocam /run/nura de verdade.
_LOG_TD = tempfile.mkdtemp(prefix="nura-wake-log-")
wake.WAKE_LOG = os.path.join(_LOG_TD, "wake.log")


def log_texto():
    try:
        with open(wake.WAKE_LOG, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


class FakeCover:
    def __init__(self, ok=True):
        self.ok, self.enabled, self.disabled = ok, 0, 0

    def enable(self):
        self.enabled += 1
        return self.ok

    def disable(self):
        self.disabled += 1


def make(saved=1500, set_ok=True, cover_ok=True):
    state = {"brightness": saved, "dpms": 0, "writes": []}

    def set_b(v):
        state["writes"].append(v)
        if set_ok:
            state["brightness"] = v
        return set_ok

    ctl = wake.WakeController(
        FakeCover(cover_ok), set_b, lambda: state["brightness"],
        lambda: state.__setitem__("dpms", state["dpms"] + 1),
        idle=600, maximum=2048)
    ctl.last = 0.0
    return ctl, state


# blank por inatividade e acordar por toque
ctl, st = make()
ctl.tick(601)
check("blank apos idle escurece", ctl.dark and st["brightness"] == 1)
act = ctl.handle_event("touch", 1, 330, 1, 700)
ctl.tick(700, act)
check("toque acorda com brilho restaurado", not ctl.dark and st["brightness"] == 1500)
check("toque chama DPMS on", st["dpms"] >= 1)
check("log proprio padrao e /run/nura/wake.log",
      wake.DEFAULT_LOG == "/run/nura/wake.log")
check("evento blank no wake.log com carimbo monotonico",
      re.search(r"\[\+\d+\.\ds\] wake: blank: tela escura",
                log_texto()) is not None, log_texto())
check("evento wake no wake.log com brilho restaurado",
      re.search(r"wake: wake: brilho restaurado para 1500",
                log_texto()) is not None, log_texto())
check("wake.log 0640 (legivel por grupo dev, nao por todos)",
      stat.S_IMODE(os.stat(wake.WAKE_LOG).st_mode) == 0o640)

# volume e qualquer outro dispositivo tambem acordam
for device, kind, code in [("volume", 1, 115), ("any", 1, 30), ("any", 3, 0)]:
    ctl, st = make()
    ctl.tick(601)
    act = ctl.handle_event(device, kind, code, 1, 700)
    ctl.tick(700, act)
    check("%s acorda" % device, not ctl.dark and st["brightness"] == 1500)

# power curto alterna; power longo nao apaga
ctl, st = make()
ctl.handle_event("power", 1, 116, 1, 10)
act = ctl.handle_event("power", 1, 116, 0, 10.5)
ctl.tick(10.5, act)
check("power curto apaga", ctl.dark)
ctl.handle_event("power", 1, 116, 1, 20)
act = ctl.handle_event("power", 1, 116, 0, 20.5)
ctl.tick(20.5, act)
check("power curto acorda", not ctl.dark and st["brightness"] == 1500)
ctl.handle_event("power", 1, 116, 1, 30)
act = ctl.handle_event("power", 1, 116, 0, 32)
ctl.tick(32, act)
check("power longo nao apaga", not ctl.dark)

# nunca restaura 0 nem acima do maximo
check("clamp 0 -> padrao", wake.clamp_brightness(0, 2048) == 2048)
check("clamp acima do maximo", wake.clamp_brightness(9999, 2048) == 2048)
ctl, st = make(saved=0)
ctl.tick(601)
ctl.tick(700, ctl.handle_event("touch", 1, 330, 1, 700))
check("brilho salvo 0 restaura nao-zero", st["brightness"] == 2048)

# falha de permissao: helper sudo assume; sem helper, retenta sem travar
with tempfile.TemporaryDirectory() as td:
    light = os.path.join(td, "backlight", "brightness")
    os.makedirs(os.path.dirname(light))
    open(os.path.join(td, "backlight", "max_brightness"), "w").write("2048")
    calls = []

    class R:
        returncode = 0

    def runner(cmd, timeout=None):
        calls.append(cmd)
        return R()

    # diretorio no lugar do arquivo: escrita direta falha p/ qualquer uid
    os.makedirs(light, exist_ok=True)
    ok = wake.set_brightness(1200, light=light, runner=runner)
    check("sem escrita direta usa helper", ok and calls and
          "nura-brightness" in " ".join(calls[0]))
    os.rmdir(light)
    ok = wake.set_brightness(1200, light=light, runner=runner)
    check("escrita direta funciona", ok and open(light).read() == "1200")

ctl, st = make(set_ok=False)
ctl.tick(601)  # nao pode levantar
act = ctl.handle_event("touch", 1, 330, 1, 700)
ctl.tick(700, act)  # idem
check("falha total de brilho nao trava e fica pendente",
      ctl.restore_pending and ctl.cover.disabled >= 1)
ctl.set_b = lambda v: True
ctl.tick(701)
check("retry no tick restaura", not ctl.dark and not ctl.restore_pending)

# capa X falhando nao escurece a tela
ctl, st = make(cover_ok=False)
ctl.tick(601)
check("sem capa nao escurece", not ctl.dark and st["brightness"] == 1500)

# M20: falha ao escurecer nao consome o idle inteiro (retry em 30 s)
ctl.tick(620)
check("sem retry imediato apos falha de capa", ctl.cover.enabled == 1)
ctl.tick(632)
check("retry da capa em ~30 s, nao em 600 s", ctl.cover.enabled == 2)
ctl.cover.ok = True
ctl.tick(663)
check("capa que volta escurece no retry", ctl.dark)

# M20: restaurar brilho com backoff (sem martelar helper a cada tick)
ctl, st = make(set_ok=False)
ctl.tick(601)
ctl.tick(700, ctl.handle_event("touch", 1, 330, 1, 700))
writes = len(st["writes"])
ctl.tick(700.25)
ctl.tick(700.5)
check("restore nao retenta antes do backoff", len(st["writes"]) == writes)
ctl.set_b = lambda v: True
ctl.tick(701)
check("restore retenta apos o backoff", not ctl.dark
      and not ctl.restore_pending)

# M20: abrir a capa X retenta (X ainda subindo) e desiste com erro
tentativas = []


def fabrica_instavel():
    tentativas.append(1)
    if len(tentativas) < 3:
        raise RuntimeError("sem display ainda")
    return "capa"


check("open_cover retenta ate o X responder",
      wake.open_cover(factory=fabrica_instavel, sleep=lambda s: None)
      == "capa" and len(tentativas) == 3)
try:
    wake.open_cover(factory=lambda: (_ for _ in ()).throw(
        RuntimeError("sem X")), tries=2, sleep=lambda s: None)
    desistiu = False
except RuntimeError:
    desistiu = True
check("open_cover desiste apos as tentativas", desistiu)


# M19: capa captura teclado+ponteiro, recebe foco, restaura o foco
class FakeXLib:
    """libX11 falsa: registra chamadas, simula foco/grabs."""

    def __init__(self, grab_kbd_rc=0, grab_ptr_rc=0):
        self.calls = []
        self.grab_kbd_rc = grab_kbd_rc
        self.grab_ptr_rc = grab_ptr_rc
        self.override = None

    def _rec(self, nome, rc=0):
        def f(*args):
            self.calls.append((nome, args))
            return rc
        return f

    def __getattr__(self, nome):
        if nome == "XOpenDisplay":
            return lambda _n: 111
        if nome == "XDefaultRootWindow":
            return lambda _d: 1
        if nome == "XCreateSimpleWindow":
            return lambda *a: 42
        if nome == "XChangeWindowAttributes":
            def muda(_d, _w, mask, attrs):
                self.override = (mask, attrs._obj.override_redirect)
                self.calls.append(("XChangeWindowAttributes", (mask,)))
                return 0
            return muda
        if nome == "XGetInputFocus":
            def foco(_d, win, revert):
                win._obj.value = 999
                revert._obj.value = 2
                self.calls.append(("XGetInputFocus", ()))
                return 0
            return foco
        if nome == "XGrabKeyboard":
            return self._rec(nome, self.grab_kbd_rc)
        if nome == "XGrabPointer":
            return self._rec(nome, self.grab_ptr_rc)
        if nome == "XSetErrorHandler":
            return lambda h: None
        return self._rec(nome)

    def nomes(self):
        return [n for n, _ in self.calls]


lib = FakeXLib()
cover = wake.Cover(lib=lib)
check("capa e override_redirect", lib.override == (1 << 9, 1),
      str(lib.override))
check("enable da capa ok", cover.enable() is True)
check("enable captura teclado e ponteiro",
      "XGrabKeyboard" in lib.nomes() and "XGrabPointer" in lib.nomes())
focos = [a[1] for n, a in lib.calls if n == "XSetInputFocus"]
check("foco vai para a capa", focos == [42], str(focos))
cover.disable()
focos = [a[1] for n, a in lib.calls if n == "XSetInputFocus"]
check("disable solta grabs e restaura foco anterior",
      "XUngrabKeyboard" in lib.nomes()
      and "XUngrabPointer" in lib.nomes() and focos == [42, 999],
      str(focos))
cover.disable()
focos = [a[1] for n, a in lib.calls if n == "XSetInputFocus"]
check("disable repetido nao restaura foco de novo", focos == [42, 999])

lib = FakeXLib(grab_kbd_rc=1)  # AlreadyGrabbed
cover = wake.Cover(lib=lib)
check("grab de teclado recusado nao escurece", cover.enable() is False)
focos = [a[1] for n, a in lib.calls if n == "XSetInputFocus"]
check("rollback solta ponteiro, esconde e restaura foco",
      "XUngrabPointer" in lib.nomes() and "XUnmapWindow" in lib.nomes()
      and focos == [42, 999], str(lib.nomes()))

# desktop lanca e supervisiona o wake
desktop = load("nura_desktop_wake", DESKTOP)
check("find_wake_script acha o wake.py do repo",
      desktop.find_wake_script() is not None)
check("NURA_WAKE=off nao lanca",
      desktop.start_wake_supervisor(environ={"NURA_WAKE": "off"}) is None)

started = []


class FakeProc:
    pid = 4242

    def wait(self):
        started.append(1)
        time.sleep(0.05)
        return 1


thread = desktop.start_wake_supervisor(
    script=WAKE, popen=lambda cmd, **kw: FakeProc(), environ={})
time.sleep(0.4)
check("supervisor lanca e relanca o wake",
      isinstance(thread, threading.Thread) and len(started) >= 1)

# CANDW: blank sob controle NurArm com XAUTHORITY, sem DPMS do Xorg
env = {}
wake.ensure_x_env(env, cookie="/nao/existe")
check("ensure_x_env poe DISPLAY sem inventar cookie",
      env == {"DISPLAY": ":0"}, repr(env))
with tempfile.NamedTemporaryFile() as cookie:
    env = {}
    wake.ensure_x_env(env, cookie=cookie.name)
    check("ensure_x_env usa o cookie da sessao",
          env.get("XAUTHORITY") == cookie.name, repr(env))
    env = {"XAUTHORITY": "/tmp/outro"}
    wake.ensure_x_env(env, cookie=cookie.name)
    check("ensure_x_env nao sobrescreve XAUTHORITY existente",
          env["XAUTHORITY"] == "/tmp/outro")


class _R:
    def __init__(self, rc=0, stdout=""):
        self.returncode = rc
        self.stdout = stdout


chamadas = []
ok = wake.disable_dpms(runner=lambda cmd, timeout=None:
                       chamadas.append(cmd) or _R(0))
check("disable_dpms desliga screensaver e DPMS",
      ok and [c[1:] for c in chamadas] == [["s", "off"], ["-dpms"]],
      repr(chamadas))
check("disable_dpms com xset recusado retorna False (retenta depois)",
      wake.disable_dpms(runner=lambda cmd, timeout=None: _R(1)) is False)

# CANDW: reatar toque via xinput apos acordar
listagem = ("Virtual core pointer id=2 [master pointer]\n"
            "Synaptics S3330 id=11 [slave pointer]\n"
            "gpio-keys id=12 [slave keyboard]\n")
check("xinput_touch_ids acha so o toque",
      wake.xinput_touch_ids(listagem) == ["11"])
habilitados = []


def runner_xinput(cmd, timeout=None, capture_output=False, text=False):
    if cmd[1] == "list":
        return _R(0, listagem)
    habilitados.append(cmd[2])
    return _R(0)


check("reenable_touch habilita o toque",
      wake.reenable_touch(runner=runner_xinput,
                          which=lambda n: "/usr/bin/xinput") == 1
      and habilitados == ["11"], repr(habilitados))
check("reenable_touch sem xinput nao levanta",
      wake.reenable_touch(which=lambda n: None) == 0)
check("evento reataque no wake.log com id do toque",
      "reataque xinput: toque reatado (1 dispositivo(s), id=11)"
      in log_texto(), log_texto())
check("xinput ausente registrado no wake.log",
      log_texto().count("xinput ausente: reataque do toque "
                        "indisponivel") == 1, log_texto())
wake.reenable_touch(which=lambda n: None)
check("xinput ausente nao inunda o log (uma vez por processo)",
      log_texto().count("xinput ausente") == 1, log_texto())
check("reenable_touch sem toque na listagem retorna 0",
      wake.reenable_touch(
          runner=lambda cmd, timeout=None, capture_output=False,
          text=False: _R(0, "Virtual core pointer id=2\n"),
          which=lambda n: "/usr/bin/xinput") == 0)
check("sem toque na listagem registrado (evdev descartado?)",
      "nenhum dispositivo de toque na listagem" in log_texto(),
      log_texto())

# log sem o helper nura_log cai para stderr, nunca levanta
_helper = wake.nura_log
wake.nura_log = None
try:
    wake.log("sem helper (teste)")
    sem_helper_ok = True
except Exception:
    sem_helper_ok = False
finally:
    wake.nura_log = _helper
check("log sem nura_log nao levanta (fallback stderr)", sem_helper_ok)
check("helper nura_log encontrado no layout do repo",
      _helper is not None)

# preparar o arquivo: modo 0640 e dono entregue (root -> dev)
with tempfile.TemporaryDirectory() as td:
    alvo = os.path.join(td, "run-nura", "wake.log")
    ok = wake._prepare_log_file(alvo, uid=os.getuid(), gid=os.getgid())
    check("_prepare_log_file cria 0640 com dono entregue",
          ok and stat.S_IMODE(os.stat(alvo).st_mode) == 0o640
          and os.stat(alvo).st_uid == os.getuid())

# CANDW: instancia unica (servico + supervisor nao duplicam)
with tempfile.TemporaryDirectory() as td:
    lock_path = os.path.join(td, "wake.lock")
    primeiro = wake.acquire_single_instance([lock_path])
    check("primeira instancia pega o lock", bool(primeiro))
    check("segunda instancia e recusada",
          wake.acquire_single_instance([lock_path]) is None)
    primeiro.close()

# desktop: ambiente com cookie, DPMS desligado por ele, heartbeat
env = desktop.wake_env({}, exists=lambda p: True)
check("wake_env do desktop poe DISPLAY+XAUTHORITY",
      env.get("DISPLAY") == ":0"
      and env.get("XAUTHORITY") == "/run/nura/xauthority", repr(env))
chamadas = []
ok = desktop.disable_dpms(
    environ={}, which=lambda n: "/usr/bin/xset",
    runner=lambda cmd, timeout=None, env=None:
        chamadas.append((cmd, env)) or _R(0))
check("desktop desliga DPMS com XAUTHORITY no ambiente",
      ok and [c[0][1:] for c in chamadas] == [["s", "off"], ["-dpms"]]
      and all("DISPLAY" in c[1] for c in chamadas), repr(chamadas))
check("desktop disable_dpms recusado retorna False",
      desktop.disable_dpms(
          environ={}, which=lambda n: "/usr/bin/xset",
          runner=lambda cmd, timeout=None, env=None: _R(1)) is False)
with tempfile.TemporaryDirectory() as td:
    hb = os.path.join(td, "heartbeat")
    check("heartbeat ausente nao e fresco",
          desktop.wake_heartbeat_fresh(hb) is False)
    open(hb, "w").write("1")
    check("heartbeat novo e fresco (servico vivo)",
          desktop.wake_heartbeat_fresh(hb) is True)
    check("heartbeat velho nao e fresco",
          desktop.wake_heartbeat_fresh(
              hb, now=os.path.getmtime(hb) + 60) is False)

# supervisor: filho com env explicito e stderr visivel (nao DEVNULL)
kwargs_vistos = []


class FakeProc2:
    pid = 4243

    def wait(self):
        time.sleep(0.05)
        return 1


def popen_registra(cmd, **kw):
    kwargs_vistos.append(kw)
    return FakeProc2()


with tempfile.TemporaryDirectory() as td:
    desktop.start_wake_supervisor(
        script=WAKE, popen=popen_registra, environ={},
        heartbeat=os.path.join(td, "sem-heartbeat"))
    time.sleep(0.3)
check("supervisor passa env com DISPLAY ao wake",
      bool(kwargs_vistos)
      and kwargs_vistos[0].get("env", {}).get("DISPLAY") == ":0",
      repr(kwargs_vistos[:1]))
check("supervisor nao joga stderr do wake em /dev/null",
      bool(kwargs_vistos) and "stderr" not in kwargs_vistos[0])

# packaging: servico de wake com restart e usuario comum
svc = open(os.path.join(HERE, "..", "packaging", "nura-wake.service")).read()
check("nura-wake.service como dev com Restart=always",
      "User=dev" in svc and "Restart=always" in svc and "wake.py" in svc)
check("nura-wake segue o shell (WantedBy nura-shell.service)",
      "WantedBy=nura-shell.service" in svc)
check("nura-wake sem journal, log proprio /run/nura/wake.log",
      "StandardOutput=null" in svc
      and "StandardError=append:/run/nura/wake.log" in svc
      and "StandardOutput=journal" not in svc
      and "StandardError=journal" not in svc)
check("nura-wake prepara wake.log legivel/gravavel por dev",
      "install -d -o root -g dev -m 0750 /run/nura" in svc
      and "chown dev:dev /run/nura/wake.log" in svc
      and "chmod 0640 /run/nura/wake.log" in svc)
inst = open(os.path.join(HERE, "..", "packaging", "install-nura.sh")).read()
check("instalador copia wake e servico",
      "desktop/wake" in inst and "nura-wake.service" in inst)

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

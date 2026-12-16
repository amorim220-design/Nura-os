#!/usr/bin/env python3
"""Regressao: tela apaga por inatividade e nao acorda (16/12/2026).

Simulacao sem hardware: blank -> toque/volume/power/qualquer entrada
-> brilho restaurado nao-zero + DPMS on; falha de permissao de brilho
cai para o helper e nao trava; wake e lancado pelo desktop.
"""
import importlib.util
import os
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
    os.chmod(os.path.dirname(light), 0o500)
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
    os.chmod(os.path.dirname(light), 0o700)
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

# packaging: servico de wake com restart e usuario comum
svc = open(os.path.join(HERE, "..", "packaging", "nura-wake.service")).read()
check("nura-wake.service como dev com Restart=always",
      "User=dev" in svc and "Restart=always" in svc and "wake.py" in svc)
inst = open(os.path.join(HERE, "..", "packaging", "install-nura.sh")).read()
check("instalador copia wake e servico",
      "desktop/wake" in inst and "nura-wake.service" in inst)

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

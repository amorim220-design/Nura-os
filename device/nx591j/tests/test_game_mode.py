#!/usr/bin/env python3
"""Modo jogo: trava termica, bateria, restore e cartao honesto."""
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
sys.path.insert(0, os.path.join(ROOT, "device/nx591j/packaging"))
sys.path.insert(0, os.path.join(ROOT, "device/nx591j/v9/src"))

import game_mode_service as gm  # noqa: E402
try:
    import nura_controlcenter as cc  # noqa: E402
except ImportError:
    cc = None  # sem cairo local; o CI exercita o cartao

CHECKS = []


def check(name, cond, extra=""):
    CHECKS.append(cond)
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, extra))
    if not cond:
        raise SystemExit(1)


class Fake:
    def __init__(self, temp=40.0, batt=(90, False), gpu=False,
                 fail_on=None):
        self.temp, self.batt, self.gpu = temp, batt, gpu
        self.fail_on = fail_on
        self.writes = []
        self.govs = [("/sys/cpu0/gov", "schedutil",
                      ["performance", "schedutil"]),
                     ("/sys/cpu1/gov", "powersave",
                      ["performance", "powersave"])]

    def service(self):
        return gm.GameMode(
            governors=lambda: list(self.govs),
            temp=lambda: self.temp,
            batt=lambda: self.batt,
            gpu=lambda: self.gpu,
            write=self.write)

    def write(self, path, value):
        if self.fail_on == path and value == "performance":
            raise PermissionError("sem permissao")
        self.writes.append((path, value))


# liga: performance nas duas, reply honesto sem GPU
f = Fake()
svc = f.service()
reply = svc.request("start")
check("liga live sem GPU", reply.startswith("live gpu=off"), reply)
check("performance nas 2 CPUs",
      f.writes == [("/sys/cpu0/gov", "performance"),
                   ("/sys/cpu1/gov", "performance")], repr(f.writes))

# trava termica ligada: >=60 desliga e restaura sozinho
f.temp = 61.0
reply = svc.refresh()
check("60C desliga blocked", reply.startswith("blocked superaquecido"),
      reply)
check("governors restaurados",
      f.writes[-2:] == [("/sys/cpu0/gov", "schedutil"),
                        ("/sys/cpu1/gov", "powersave")], repr(f.writes))
check("nao religa sozinho", svc.refresh().startswith("blocked"))

# recusa ligar quente / bateria baixa sem carregador
check("55C recusa ligar",
      Fake(temp=55.0).service().request("start")
      .startswith("blocked superaquecido"))
check("bateria 20% sem carregador recusa",
      Fake(batt=(20, False)).service().request("start")
      .startswith("blocked bateria-baixa"))
check("bateria 20% carregando liga",
      Fake(batt=(20, True)).service().request("start")
      .startswith("live"))
check("sem bateria legivel nao inventa bloqueio",
      Fake(batt=(None, False)).service().request("start")
      .startswith("live"))

# sem governor performance / escrita parcial desfaz tudo
svc = gm.GameMode(governors=lambda: [("/g", "schedutil", ["schedutil"])],
                  temp=lambda: 40.0, batt=lambda: (90, False),
                  gpu=lambda: True, write=lambda p, v: None)
check("sem performance blocked",
      svc.request("start").startswith(
          "blocked sem-governor-performance gpu=on"))
f = Fake(fail_on="/sys/cpu1/gov")
reply = f.service().request("start")
check("escrita parcial vira error", reply.startswith("error"), reply)
check("parcial desfeito",
      f.writes == [("/sys/cpu0/gov", "performance"),
                   ("/sys/cpu0/gov", "schedutil")], repr(f.writes))

# stop restaura; shutdown idem
f = Fake(gpu=True)
svc = f.service()
check("gpu=on reportado", "gpu=on" in svc.request("start"))
check("stop idle", svc.request("stop").startswith("idle"))
f = Fake()
svc = f.service()
svc.request("start")
svc.shutdown()
check("shutdown restaura", f.writes[-1] == ("/sys/cpu1/gov", "powersave"))

# leituras sysfs reais (arvore falsa)
import tempfile  # noqa: E402
with tempfile.TemporaryDirectory() as td:
    cpu = os.path.join(td, "devices/system/cpu/cpu0/cpufreq")
    os.makedirs(cpu)
    open(os.path.join(cpu, "scaling_governor"), "w").write("schedutil\n")
    open(os.path.join(cpu, "scaling_available_governors"), "w").write(
        "performance schedutil\n")
    zone = os.path.join(td, "class/thermal/thermal_zone0")
    os.makedirs(zone)
    open(os.path.join(zone, "temp"), "w").write("47000\n")
    bat = os.path.join(td, "class/power_supply/battery")
    os.makedirs(bat)
    open(os.path.join(bat, "type"), "w").write("Battery\n")
    open(os.path.join(bat, "capacity"), "w").write("84\n")
    open(os.path.join(bat, "status"), "w").write("Charging\n")
    check("sysfs governors", gm.cpu_governors(td)[0][1] == "schedutil")
    check("sysfs temp miligraus", gm.max_temp_c(td) == 47.0)
    check("sysfs bateria", gm.battery(td) == (84, True))
    check("sysfs sem gpu", gm.gpu_present(td, td) is False)

# cartao: offline honesto, parse do protocolo
if cc is not None:
    probe = cc.probe_game_mode("/run/nura/nao-existe/toggle")
    check("cartao offline indisponivel",
          not probe["available"] and "nura-game-mode" in probe["reason"])

print("OK %d checks" % len(CHECKS))

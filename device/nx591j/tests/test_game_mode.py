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
    check("sysfs sem gpu", gm.gpu_present(td, td, td) is False)

# GPU honesta (Etapa A): render node do display msm existe mesmo com
# a Adreno disabled no DT -- gpu=on so com DT habilitado + render.
def _arvore_gpu(td, status, render=True, no="gpu@1c00000",
                compatible=b"qcom,adreno-510.0\x00qcom,adreno\x00"):
    sysr = os.path.join(td, "sys")
    devr = os.path.join(td, "dev")
    procr = os.path.join(td, "proc")
    if render:
        os.makedirs(os.path.join(devr, "dri"))
        open(os.path.join(devr, "dri", "renderD128"), "w").close()
    if status is not None:
        node = os.path.join(procr, "device-tree", "soc", no)
        os.makedirs(node)
        if compatible is not None:
            open(os.path.join(node, "compatible"), "wb").write(compatible)
        if status:
            open(os.path.join(node, "status"), "wb").write(
                status.encode() + b"\x00")
    return sysr, devr, procr

with tempfile.TemporaryDirectory() as td:
    check("DT disabled + render do display = gpu off",
          gm.gpu_present(*_arvore_gpu(td, "disabled")) is False)
with tempfile.TemporaryDirectory() as td:
    check("DT okay + render = gpu on",
          gm.gpu_present(*_arvore_gpu(td, "okay")) is True)
with tempfile.TemporaryDirectory() as td:
    check("DT sem status + render = gpu on",
          gm.gpu_present(*_arvore_gpu(td, "")) is True)
with tempfile.TemporaryDirectory() as td:
    check("DT okay sem render = gpu off",
          gm.gpu_present(*_arvore_gpu(td, "okay", render=False))
          is False)
with tempfile.TemporaryDirectory() as td:
    check("sem DT + render decide (dev x86)",
          gm.gpu_present(*_arvore_gpu(td, None)) is True)
with tempfile.TemporaryDirectory() as td:
    # gpucc e clock controller, nao a GPU: DT legivel sem no de GPU
    check("so gpucc no DT + render = gpu off",
          gm.gpu_present(*_arvore_gpu(
              td, "okay", no="gpucc@1930000",
              compatible=b"qcom,gcc-msm8976\x00")) is False)

# cartao: offline honesto, parse do protocolo
if cc is not None:
    probe = cc.probe_game_mode("/run/nura/nao-existe/toggle")
    check("cartao offline indisponivel",
          not probe["available"] and "nura-game-mode" in probe["reason"])

# cliente compartilhado (Control Center + Game Hub): socket real
import socket  # noqa: E402
import threading  # noqa: E402
import nura_game_mode_client as client  # noqa: E402

check("control center usa o cliente compartilhado",
      cc is None or cc.game_mode_request is client.game_mode_request)
with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "toggle")
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    srv.listen(4)
    replies = {"status": "idle gpu=off temp=47",
               "start": "blocked bateria-baixa gpu=off temp=40",
               "stop": "idle gpu=off temp=46"}

    def serve():
        for _ in range(3):
            conn, _ = srv.accept()
            with conn:
                cmd = conn.recv(32).decode("ascii").strip()
                conn.sendall(replies[cmd].encode("ascii"))

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    check("cliente parse status",
          client.game_mode_request("status", path)
          == ("idle", "", False, 47.0))
    state, reason, gpu, temp = client.game_mode_request("start", path)
    check("cliente parse blocked bateria",
          (state, reason) == ("blocked", "bateria-baixa"))
    check("motivo em linguagem do dono",
          "30%" in client.game_mode_reason_text(reason))
    check("cliente parse stop",
          client.game_mode_request("stop", path)[0] == "idle")
    t.join(timeout=2)
    srv.close()

# CANDV/CANDW 19/12/2026: diretorio do socket alcancavel pelo
# desktop. RuntimeDirectoryGroup nao existe no systemd 262 do
# aparelho; quem acerta grupo/modo e o servico ao subir.
unit = open(os.path.join(ROOT, "device/nx591j/packaging",
                         "nura-game-mode.service")).read()
check("unidade sem RuntimeDirectoryGroup inexistente",
      "RuntimeDirectoryGroup=" not in unit)
check("unidade mantem RuntimeDirectoryMode=0750",
      "RuntimeDirectoryMode=0750" in unit)
import stat as _stat
import tempfile as _tempfile
with _tempfile.TemporaryDirectory() as _td:
    _rt = os.path.join(_td, "game-mode")
    gm.fix_runtime_dir(_rt)
    check("fix_runtime_dir modo 0750",
          _stat.S_IMODE(os.stat(_rt).st_mode) == 0o750)

print("OK %d checks" % len(CHECKS))

#!/usr/bin/env python3
"""Testes do broker de energia (A2), simulados, sem hardware."""
import importlib.util
import os
import pathlib
import socket
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "power_broker", ROOT / "device/nx591j/packaging/power_broker.py")
pb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pb)

checks = 0
def ok(cond, msg):
    global checks
    checks += 1
    assert cond, msg
    print("[ OK ]", msg)

tmp = tempfile.mkdtemp()
sysfs = os.path.join(tmp, "sys")
ctrl = os.path.join(sysfs, "class/power_supply/battery/input_current_limit")
os.makedirs(os.path.dirname(ctrl))
pathlib.Path(ctrl).write_text("0\n")
state = os.path.join(tmp, "wall/state")
calls = []
class R: returncode = 0
broker = pb.Broker(sysfs_root=sysfs, state_path=state,
                   runner=lambda argv, **kw: calls.append(argv) or R())

# peercred/autorizacao: dev so status; estranho nada; root tudo
dev = pb._dev_uid()
if dev is not None:
    ok(broker.handle("status", dev).startswith("ok"), "dev le status")
    ok("erro" in broker.handle("charge tomada", dev), "dev direto nao comanda carga")
    ok("erro" in broker.handle("power reboot", dev), "dev direto nao reinicia")
ok("erro" in broker.handle("status", 424242), "uid estranho recusado")
ok("erro" in broker.handle("rm -rf /", 0), "comando livre recusado")
ok("erro" in broker.handle("charge ligar", 0), "acao de carga invalida recusada")
ok("erro" in broker.handle("power halt", 0), "acao de energia invalida recusada")

# carga: tomada liga no no conhecido, publica estado do contrato
ok(broker.handle("charge tomada", 0) == "ok ativo", "tomada ativa")
ok(pathlib.Path(ctrl).read_text().strip() == "700000", "limite 700 mA escrito")
data = dict(l.split("=", 1) for l in pathlib.Path(state).read_text().splitlines())
ok(data["state"] == "ativo" and float(data["updated"]) > 0, "estado publicado state/updated")
ok(broker.handle("charge desligar", 0) == "ok desligado", "desligar volta")
ok(pathlib.Path(ctrl).read_text().strip() == "0", "controle zerado")

# A12: estado desconhecido/pendente nunca liga
broker.state = "restauracao_pendente"
ok("erro" in broker.handle("charge tomada", 0), "estado pendente nao liga")
broker.state = "desconhecido"
ok("erro" in broker.handle("charge tomada", 0), "estado desconhecido nao liga")

# sem controle sysfs: falha fechada, nao inventa
broker2 = pb.Broker(sysfs_root=os.path.join(tmp, "vazio"),
                    state_path=os.path.join(tmp, "wall2/state"))
ok("erro" in broker2.handle("charge tomada", 0), "sem controle sysfs recusa tomada")
ok(broker2.handle("charge desligar", 0) == "ok desligado", "desligar sempre seguro")

# temperatura interrompe; prazo encerra
broker.state = "desligado"
broker.handle("charge tomada", 0)
tz = os.path.join(sysfs, "class/thermal/thermal_zone0")
os.makedirs(tz, exist_ok=True)
pathlib.Path(tz, "temp").write_text("60000\n")
broker.tick()
ok(broker.state == "interrompido", "temperatura alta interrompe")
pathlib.Path(tz, "temp").write_text("40000\n")
broker.handle("charge tomada", 0)
broker.deadline = broker.clock() - 1
broker.tick()
ok(broker.state == "tempo_encerrado", "prazo de 2 h encerra sessao")

# power por argv absoluto, sem shell
ok(broker.handle("power reboot", 0) == "ok reboot", "reboot via broker")
ok(calls[-1] == ["/sbin/reboot"], "argv absoluto sem shell")
ok(broker.handle("power poweroff", 0) == "ok poweroff", "poweroff via broker")

# socket real + peercred do processo de teste
sock_path = os.path.join(tmp, "power.sock")
broker3 = pb.Broker(sysfs_root=sysfs, state_path=os.path.join(tmp, "wall3/state"),
                    dev_uid=os.getuid())
t = threading.Thread(target=broker3.serve, args=(sock_path,), daemon=True)
t.start()
for _ in range(50):
    if os.path.exists(sock_path):
        break
    time.sleep(0.05)
with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(4); s.connect(sock_path)
    s.sendall(b"status\n")
    ok(s.recv(128).decode().startswith("ok"), "socket real responde status")
ok(oct(os.stat(sock_path).st_mode)[-3:] == "660", "socket 0660")
broker3._stop.set()

# helpers/sudoers: argumentos fixos, sem shell
for nome in ("nura-power", "nura-charge-control"):
    texto = (ROOT / "device/nx591j/packaging" / nome).read_text()
    ok("shell=True" not in texto and "os.system" not in texto, nome + " sem shell")
sudoers = (ROOT / "device/nx591j/packaging/nura-power-sudoers").read_text()
ok("nura-power reboot" in sudoers and "nura-charge-control tomada" in sudoers
   and "ALL=(ALL)" not in sudoers, "sudoers estreito com argumentos fixos")

# instalador dry-run anuncia broker/helpers sem alterar
import subprocess
out = subprocess.run(["sh", str(ROOT / "device/nx591j/packaging/install-nura.sh"),
                      "--dry-run"], capture_output=True, text=True)
ok(out.returncode == 0 and "power_broker.py" in out.stdout
   and "nura-charge-control" in out.stdout, "dry-run anuncia broker e helpers")

print("TODOS OS TESTES PASSARAM (%d checks)" % checks)

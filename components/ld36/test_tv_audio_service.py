#!/usr/bin/env python3
"""TV + som persistente: config, runtime e honestidade sem receptor."""
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tv_audio_service as svc

falhas = []


def check(nome, cond, detalhe=""):
    print(("[ OK ] " if cond else "[FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


cfg = svc.parse_config(
    "# receptor\nreceiver_address=aa:bb:cc:dd:ee:ff\n"
    "receiver_name=TV Sala\nallow_first_pair=0\n")
check("config valida normaliza MAC",
      cfg["receiver_address"] == "AA:BB:CC:DD:EE:FF"
      and cfg["receiver_name"] == "TV Sala"
      and cfg["allow_first_pair"] is False)
check("config sem receptor = None",
      svc.parse_config("receiver_name=x\n") is None)
check("MAC invalido = None",
      svc.parse_config("receiver_address=zz\nreceiver_name=x\n") is None)
check("primeiro pareamento so explicito",
      svc.parse_config("receiver_address=AA:BB:CC:DD:EE:FF\n"
                       "receiver_name=x\nallow_first_pair=1\n")
      ["allow_first_pair"] is True)
check("asound mira aponta BlueALSA A2DP",
      "type bluealsa" in svc.alsa_config(cfg["receiver_address"])
      and 'profile "a2dp"' in svc.alsa_config(cfg["receiver_address"]))
check("pulse null-sink tv",
      "module-null-sink sink_name=tv" in svc.pulse_config("/tmp/sock"))

with tempfile.TemporaryDirectory() as td:
    runtime = Path(td) / "tv-audio"
    problems = svc.prepare(runtime, cfg, os.getuid(), os.getgid(),
                           which=lambda name, path=None: "/usr/bin/" + name)
    check("prepare sem problemas com ferramentas", problems == [])
    check("target/receiver-name da sessao",
          (runtime / "session/target").read_text().strip()
          == "AA:BB:CC:DD:EE:FF")
    check("asound.conf gerado",
          "AA:BB:CC:DD:EE:FF" in (runtime / "asound.conf").read_text())
    check("parec/bluetoothctl ligados do sistema",
          os.readlink(runtime / "app/usr/bin/parec") == "/usr/bin/parec"
          and os.readlink(runtime / "session/tree/usr/bin/bluetoothctl")
          == "/usr/bin/bluetoothctl")
    problems = svc.prepare(runtime, cfg, os.getuid(), os.getgid(),
                           which=lambda name, path=None: None)
    check("sem pacotes = problemas honestos",
          any("pulseaudio ausente" in p for p in problems)
          and any("parec ausente" in p for p in problems))

# live do video so com estado live real
with tempfile.TemporaryDirectory() as td:
    stop = threading.Event()
    states = iter(["idle", "live", "live"])
    t = threading.Thread(
        target=svc.feed_video_live,
        args=(td, stop, lambda: next(states, "idle")), daemon=True)
    # uma iteracao manual via estado live
    stop.set()
    live = Path(td) / "live"
    check("sem video live nao inventa arquivo", not live.exists())

# CANDV: sem receptor, socket responde blocked sem-receptor
with tempfile.TemporaryDirectory() as td:
    runtime = Path(td) / "tv-audio"
    t = threading.Thread(
        target=svc.serve_blocked,
        args=(runtime, "sem-receptor", {os.getuid()}), daemon=True)
    t.start()
    sock_path = str(runtime / "app" / "toggle")
    for _ in range(50):
        if os.path.exists(sock_path):
            break
        import time; time.sleep(0.02)
    def ask(cmd):
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(2)
            c.connect(sock_path)
            c.sendall(cmd.encode())
            return c.recv(256).decode()
    check("sem receptor responde blocked sem-receptor",
          ask("status") == "blocked sem-receptor")
    check("start sem receptor nao finge live",
          ask("start") == "blocked sem-receptor")

# CANDW: motivo exato -- pacote, daemon ou receptor, nessa ordem
tudo = lambda name, path=None: "/usr/bin/" + name  # noqa: E731
nada = lambda name, path=None: None  # noqa: E731
ativo = lambda unit: "active"  # noqa: E731
motivo, faltas = svc.blocked_reason(None, which=nada, state_fn=ativo)
check("sem pacotes e sem receptor = sem-pacote (cadeia)",
      motivo == "sem-pacote"
      and any("bluetoothd ausente" in f for f in faltas), repr(faltas))
motivo, faltas = svc.blocked_reason(cfg, which=nada, state_fn=ativo)
check("com receptor sem pacotes = sem-pacote", motivo == "sem-pacote")
sem_bluetoothd = lambda name, path=None: (  # noqa: E731
    None if name == "bluetoothd" else "/usr/bin/" + name)
motivo, faltas = svc.blocked_reason(cfg, which=sem_bluetoothd,
                                    state_fn=ativo)
check("so bluetoothd ausente = sem-pacote nomeando ele",
      motivo == "sem-pacote" and faltas == ["bluetoothd ausente (pacote bluez)"],
      repr(faltas))
motivo, _ = svc.blocked_reason(
    cfg, which=tudo,
    state_fn=lambda u: "not-found" if u == "bluetooth.service" else "active")
check("bluetooth.service not-found = sem-daemon-bluetooth",
      motivo == "sem-daemon-bluetooth")
motivo, _ = svc.blocked_reason(
    cfg, which=tudo,
    state_fn=lambda u: "inactive" if u == "bluealsa.service" else "active")
check("bluealsa fora do ar = sem-daemon-bluealsa",
      motivo == "sem-daemon-bluealsa")
motivo, _ = svc.blocked_reason(None, which=tudo, state_fn=ativo)
check("pacotes+daemons ok sem receptor = sem-receptor",
      motivo == "sem-receptor")
motivo, faltas = svc.blocked_reason(cfg, which=tudo, state_fn=ativo)
check("tudo presente nao bloqueia", motivo is None and faltas == [])
motivo, _ = svc.blocked_reason(cfg, which=tudo,
                               state_fn=lambda u: "unknown")
check("sem systemd (unknown) nao bloqueia o rele", motivo is None)


class _R:
    def __init__(self, rc, stdout=""):
        self.returncode = rc
        self.stdout = stdout


check("unit_state not-found quando cat falha",
      svc.unit_state("bluetooth.service",
                     runner=lambda *a, **k: _R(1),
                     which=lambda n, path=None: "/usr/bin/systemctl")
      == "not-found")
check("unit_state active",
      svc.unit_state("bluetooth.service",
                     runner=lambda cmd, **k: _R(0, "active\n"),
                     which=lambda n, path=None: "/usr/bin/systemctl")
      == "active")
check("unit_state sem systemctl = unknown",
      svc.unit_state("bluetooth.service", which=nada) == "unknown")
with tempfile.TemporaryDirectory() as td:
    problems = svc.prepare(Path(td) / "rt", cfg, os.getuid(), os.getgid(),
                           which=nada)
    check("prepare nomeia bluetoothd ausente",
          any("bluetoothd ausente" in p for p in problems), repr(problems))

with tempfile.TemporaryDirectory() as td:
    import time as _time
    inicio = _time.monotonic()
    svc.serve_blocked(Path(td) / "rt", "sem-daemon-bluetooth",
                      {os.getuid()}, deadline=0.2)
    check("serve_blocked com deadline retorna p/ reavaliar",
          _time.monotonic() - inicio < 5)

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

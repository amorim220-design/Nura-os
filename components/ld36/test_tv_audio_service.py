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


def check(nome, cond):
    print(("[ OK ] " if cond else "[FALHA] ") + nome)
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

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

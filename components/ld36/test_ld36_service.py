#!/usr/bin/env python3
"""Servico persistente LD36: estados, start/stop simulados, socket."""
import io
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ld36_service as svc

falhas = []


def check(nome, cond):
    print(("[ OK ] " if cond else "[FALHA] ") + nome)
    if not cond:
        falhas.append(nome)


class FakeProc:
    """Filho falso: emite as linhas e fica vivo ate terminate()."""

    def __init__(self, lines=(), die=False):
        self.pid = 424242
        self._lines = [(l + "\n").encode() for l in lines]
        self._die = die
        self.terminated = False
        self._done = threading.Event()
        if die:
            self._done.set()
        outer = self

        class _Out:
            def __iter__(self):
                for line in outer._lines:
                    yield line
                outer._done.wait(5)

        self.stdout = _Out()

    def wait(self):
        self._done.wait(5)
        return 1 if self._die else 0

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True
        self._done.set()


# start -> starting -> live (linha "mode" do filho)
proc = FakeProc(["ready", "mode Mode(width=1280, height=720)"])
s = svc.Session(spawn=lambda: proc, gadget_ready=lambda: True)
check("idle inicial", s.request("status") == "idle")
check("start devolve starting", s.request("start") == "starting")
for _ in range(50):
    if s.state() == "live":
        break
    time.sleep(0.02)
check("live apos mode do filho", s.state() == "live")
check("start repetido nao duplica", s.request("start") == "live")

# stop -> stopping -> idle (killpg falha p/ pid falso, cai p/ terminate)
check("stop devolve stopping", s.request("stop") == "stopping")
check("filho recebeu terminate", proc.terminated)

# filho morre sozinho -> error, nunca live falso
proc2 = FakeProc(["ready"], die=True)
s2 = svc.Session(spawn=lambda: proc2, gadget_ready=lambda: True)
s2.request("start")
for _ in range(50):
    if s2.state() == "error":
        break
    time.sleep(0.02)
check("morte do filho vira error", s2.state() == "error")
check("stop sem sessao volta a idle", s2.request("stop") == "idle")

# gadget nao pronto -> blocked, sem spawn
spawned = []
s3 = svc.Session(spawn=lambda: spawned.append(1),
                 gadget_ready=lambda: False)
check("gadget ocupado vira blocked", s3.request("start") == "blocked")
check("blocked nao spawna", not spawned)

# spawn quebrado -> error
def boom():
    raise OSError("sem python")
s4 = svc.Session(spawn=boom, gadget_ready=lambda: True)
check("spawn quebrado vira error", s4.request("start") == "error")

# socket real: protocolo de tres palavras, peercred do proprio uid
with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "ld36-live.sock")
    session = svc.Session(spawn=lambda: FakeProc(["mode x"]),
                          gadget_ready=lambda: True)
    th = threading.Thread(
        target=svc.serve, args=(path, session, {os.getuid()}),
        daemon=True)
    th.start()
    for _ in range(50):
        if os.path.exists(path):
            break
        time.sleep(0.02)

    def ask(cmd):
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(2)
            c.connect(path)
            c.sendall(cmd.encode())
            return c.recv(256).decode()

    check("socket status idle", ask("status") == "idle")
    check("socket start starting", ask("start") == "starting")
    check("socket stop stopping/idle",
          ask("stop") in ("stopping", "idle"))
    # comando invalido: sem resposta, servico continua vivo
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(2)
        c.connect(path)
        c.sendall(b"rm -rf /")
        check("comando invalido sem resposta", c.recv(32) == b"")
    check("servico vivo apos invalido", ask("status") in svc.STATES)
    mode = oct(os.stat(path).st_mode & 0o777)
    check("socket 0660", mode == "0o660")

# CANDV: log proprio + ultima linha de erro no status
with tempfile.TemporaryDirectory() as td:
    log = os.path.join(td, "ld36.log")
    proc3 = FakeProc(["ready", "error: handshake AOA timeout"], die=True)
    s5 = svc.Session(spawn=lambda: proc3, gadget_ready=lambda: True,
                     log_path=log)
    s5.request("start")
    for _ in range(50):
        if s5.state() == "error":
            break
        time.sleep(0.02)
    check("log proprio guarda saida do filho",
          "handshake AOA timeout" in open(log).read())
    check("status_detail expoe ultima linha de erro",
          s5.status_detail() == "error: handshake AOA timeout")

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

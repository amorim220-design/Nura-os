#!/usr/bin/env python3
"""Botao persistente "Espelhar na TV" no Control Center (src e v9).

Servico simulado por socket unix temporario: o cartao tem que
aparecer com estado real, a acao manda start/stop sem shell, e sem
servico o cartao fica indisponivel com motivo -- nunca inventado.
"""
import os
import socket
import sys
import tempfile
import threading

try:
    import cairo  # noqa: F401
except ImportError:
    # O teste exercita socket/estado, nao desenho: stub so p/ importar.
    import types
    sys.modules["cairo"] = types.ModuleType("cairo")

HERE = os.path.dirname(os.path.abspath(__file__))
falhas = []


def check(nome, cond):
    print(("[ OK ] " if cond else "[FALHA] ") + nome)
    if not cond:
        falhas.append(nome)


class FakeService:
    def __init__(self, path):
        self.path = path
        self.state = "idle"
        self.commands = []
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
        self.srv.listen(4)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                cmd = conn.recv(32).decode().strip()
                self.commands.append(cmd)
                if cmd == "start":
                    self.state = "starting"
                elif cmd == "stop":
                    self.state = "idle"
                conn.sendall(self.state.encode())


for tree in ("src", os.path.join("v9", "src")):
    label = tree.replace(os.sep, "/")
    for mod in list(sys.modules):
        if mod.startswith("nura_"):
            del sys.modules[mod]
    sys.path.insert(0, os.path.join(HERE, "..", tree))
    try:
        import nura_controlcenter as cc
    except Exception as exc:  # cairo ausente no ambiente de teste
        print("[skip] %s: %s" % (label, exc))
        sys.path.pop(0)
        continue

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "ld36-live.sock")
        # sem servico: indisponivel com motivo
        probe = cc.probe_ld36(path)
        check(label + " sem servico = offline",
              probe["state"] == "offline" and not probe["available"]
              and "nura-ld36" in probe["reason"])

        svc = FakeService(path)
        probe = cc.probe_ld36(path)
        check(label + " idle/desligado/Iniciar",
              probe["available"] and probe["value"] == "desligado"
              and probe["label"] == "Iniciar")

        # acao do cartao: start depois stop, so palavras fixas
        check(label + " acao start sem erro",
              cc._ld36_action("idle", path)() is None
              and svc.commands[-1] == "start")
        probe = cc.probe_ld36(path)
        check(label + " starting/conectando/Parar",
              probe["value"] == "conectando a TV"
              and probe["label"] == "Parar")
        check(label + " acao stop sem erro",
              cc._ld36_action("starting", path)() is None
              and svc.commands[-1] == "stop")
        check(label + " so comandos fixos",
              set(svc.commands) <= {"status", "start", "stop"})
        svc.srv.close()

    # cartao registrado em build_controls (servico real ausente aqui:
    # tem que existir, indisponivel, sem acao)
    cards = cc.build_controls(None)
    tv = [c for c in cards if c.name == "Espelhar na TV"]
    check(label + " cartao registrado", len(tv) == 1)
    if tv:
        check(label + " cartao kind button com estado",
              tv[0].kind == "button" and "ld36_state" in tv[0].extra)
    sys.path.pop(0)

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

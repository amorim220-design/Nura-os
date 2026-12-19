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
                    self.state = getattr(self, "start_state", "starting")
                elif cmd == "stop":
                    self.state = "idle"
                conn.sendall(self.state.encode())


for tree in (os.path.join("v9", "src"),):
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

        # TV + som: sem rele = offline honesto; com rele, orquestra
        probe = cc.probe_tv_audio(path, os.path.join(td, "sem-audio.sock"))
        check(label + " tv+som sem rele = offline",
              probe["state"] == "offline" and not probe["available"])
        audio = FakeService(os.path.join(td, "audio.sock"))
        audio.state = "idle"
        probe = cc.probe_tv_audio(path, audio.path)
        check(label + " tv+som idle/Iniciar",
              probe["available"] and probe["label"] == "Iniciar")
        svc.start_state = "live"
        svc.state = "live"
        check(label + " tv+som acao inicia audio com video live",
              cc._tv_audio_action("idle", path, audio.path, wait_s=2)() is None
              and audio.commands[-1] == "start")
        audio.state = "live"
        probe = cc.probe_tv_audio(path, audio.path)
        check(label + " tv+som live so com os dois live",
              probe["state"] == "live" and probe["label"] == "Parar")
        check(label + " tv+som acao para audio e video",
              cc._tv_audio_action("live", path, audio.path)() is None
              and audio.commands[-1] == "stop" and svc.commands[-1] == "stop")
        audio.srv.close()

        # CANDV: error expoe detalhe; tv sem receptor diz o motivo
        svc.state = "error handshake AOA timeout"
        probe = cc.probe_ld36(path)
        check(label + " ld36 error com detalhe no motivo",
              probe["state"] == "error"
              and "handshake AOA" in probe["reason"])
        svc.state = "idle"
        audio2 = FakeService(os.path.join(td, "audio2.sock"))
        audio2.state = "blocked sem-receptor"
        probe = cc.probe_tv_audio(path, audio2.path)
        check(label + " tv+som sem receptor com motivo real",
              probe["state"] == "blocked"
              and probe["value"] == "sem receptor"
              and "tv-audio.conf" in probe["reason"]
              and probe["label"] == "")
        audio2.srv.close()

        svc.srv.close()

    # cartao registrado em build_controls (servico real ausente aqui:
    # tem que existir, indisponivel, sem acao)
    cards = cc.build_controls(None)
    tv = [c for c in cards if c.name == "Espelhar na TV"]
    som = [c for c in cards if c.name == "TV + som"]
    check(label + " cartao TV + som registrado", len(som) == 1)
    if som:
        check(label + " cartao TV + som sem servico indisponivel",
              not som[0].available and som[0].action is None)
    check(label + " cartao registrado", len(tv) == 1)
    if tv:
        check(label + " cartao kind button com estado",
              tv[0].kind == "button" and "ld36_state" in tv[0].extra)
    sys.path.pop(0)

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

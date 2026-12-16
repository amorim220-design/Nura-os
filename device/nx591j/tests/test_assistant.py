#!/usr/bin/env python3
"""Testes do assistente pessoal (Jarvis) — simulados, sem rede/chave.

    python3 test_assistant.py
"""
import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.normpath(os.path.join(_HERE, "..", "src"))
sys.path.insert(0, _SRC)

import nura_assistant as A  # noqa: E402

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


def fake_runner_factory(log):
    def runner(argv, timeout=10.0, stdin_text=None):
        log.append(list(argv))
        return 0, ""
    return runner


def main():
    print("NURA OS — assistente pessoal (simulado)")

    # config: chave em arquivo exige 0600
    with tempfile.TemporaryDirectory() as td:
        cfg_path = os.path.join(td, "assistant.json")
        with open(cfg_path, "w") as f:
            json.dump({"name": "Jarvis", "api_key": "chave-de-teste"}, f)
        os.chmod(cfg_path, 0o644)
        try:
            A.load_config(paths=(cfg_path,), environ={})
            check("chave em arquivo 0644 recusada", False)
        except A.ConfigError:
            check("chave em arquivo 0644 recusada", True)
        os.chmod(cfg_path, 0o600)
        cfg = A.load_config(paths=(cfg_path,), environ={})
        check("config 0600 carrega nome/chave",
              cfg["name"] == "Jarvis" and cfg["api_key"] == "chave-de-teste")
        cfg2 = A.load_config(paths=(), environ={
            "NURA_ASSISTANT_API_KEY": "do-ambiente"})
        check("chave por ambiente", cfg2["api_key"] == "do-ambiente")

    # offline honesto
    log = []
    actions = A.Actions(runner=fake_runner_factory(log),
                        status_fn=lambda: "4 nucleos online; 42 C")
    off = A.Assistant(cfg={"name": "Jarvis", "api_key": "",
                           "base_url": "https://x", "model": "m",
                           "speak": True},
                      provider=A.Provider({"api_key": ""}),
                      actions=actions)
    r = off.ask("como esta o sistema?")
    check("offline status local", "4 nucleos" in r["texto"]
          and r["fonte"] == "local")
    r = off.ask("brilho 40")
    check("offline brilho via helper argv fixo",
          log[-1] == ["sudo", "-n", "/usr/bin/nura-brightness", "40"])
    r = off.ask("conte uma piada sobre fisica quantica")
    check("offline admite limite", "modo local" in r["texto"])
    r = off.ask("espelhar na tv")
    check("LD36 ausente = indisponivel real",
          "nao esta instalado" in r["texto"])

    # online simulado: conversa e acao proposta validada
    def transport(url, payload, key):
        ultima = payload["messages"][-1]["content"]
        if "brilho" in ultima:
            content = json.dumps({"resposta": "Pois nao, Johnny.",
                                  "acao": {"nome": "brilho",
                                           "args": {"percentual": 70}}})
        elif "desligar" in ultima:
            content = json.dumps({"resposta": "Desligando.",
                                  "acao": {"nome": "energia",
                                           "args": {"comando":
                                                    "poweroff"}}})
        elif "shell" in ultima:
            content = json.dumps({"resposta": "Tentando.",
                                  "acao": {"nome": "shell_livre",
                                           "args": {"cmd": "rm -rf /"}}})
        else:
            content = "A suas ordens, Johnny."
        return {"choices": [{"message": {"content": content}}]}

    cfg_on = {"name": "Jarvis", "api_key": "k", "base_url": "https://x",
              "model": "m", "speak": True, "tts_model": "t",
              "tts_voice": "v", "stt_model": "s"}
    log2 = []
    on = A.Assistant(cfg=cfg_on,
                     provider=A.Provider(cfg_on, transport=transport),
                     actions=A.Actions(
                         runner=fake_runner_factory(log2),
                         status_fn=lambda: "ok"))
    r = on.ask("ola Jarvis")
    check("online conversa", "ordens" in r["texto"]
          and r["fonte"] == "online")
    r = on.ask("brilho em 70")
    check("online acao validada executa",
          log2[-1][-1] == "70" and "70%" in r["texto"])
    r = on.ask("pode desligar o aparelho")
    check("destrutiva pede confirmacao, nao executa",
          r.get("needs_confirmation") and
          not any("/usr/bin/nura-power" in a for a in log2))
    r = on.ask("sim")
    check("confirmacao executa energia",
          any("/usr/bin/nura-power" in a and "poweroff" in a for a in log2))
    r = on.ask("rode um shell livre")
    check("acao fora do registro recusada", "recusada" in r["texto"])

    # validacoes diretas
    try:
        actions.execute("brilho", {"percentual": 900})
        check("brilho fora da faixa recusado", False)
    except A.ActionError:
        check("brilho fora da faixa recusado", True)
    try:
        actions.execute("listar_arquivos", {"pasta": "../.."})
        check("arquivos confinados ao home", False)
    except A.ActionError:
        check("arquivos confinados ao home", True)
    r = actions.execute("energia", {"comando": "reboot"})
    check("energia sem confirmacao nao executa",
          r.get("needs_confirmation") is True)

    # voz: fallbacks honestos e TTS local argv fixo
    log3 = []
    voice = A.Voice(cfg_on, A.Provider({"api_key": ""}),
                    runner=fake_runner_factory(log3),
                    which=lambda n: "/usr/bin/espeak-ng"
                    if n == "espeak-ng" else None)
    check("TTS local espeak-ng", voice.speak("ola") == "espeak-ng"
          and log3[-1][0] == "espeak-ng")
    voice2 = A.Voice(cfg_on, A.Provider({"api_key": ""}),
                     runner=fake_runner_factory([]),
                     which=lambda n: None)
    try:
        voice2.record()
        check("sem arecord = erro honesto", False)
    except A.ActionError:
        check("sem arecord = erro honesto", True)
    try:
        voice2.transcribe("/tmp/x.wav")
        check("sem STT = erro honesto", False)
    except A.ActionError:
        check("sem STT = erro honesto", True)

    # painel: instancia, conversa e desenha (cairo se houver)
    app = A.AssistantApp(assistant=off)
    r = app.submit("status")
    check("painel conversa offline", r and "4 nucleos" in r["texto"])
    try:
        import cairo
        from nura_theme import Theme
        from nura_ui import Painter
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 900, 700)
        painter = Painter(cairo.Context(surface), Theme("neon"))
        app.draw(painter)
        check("painel desenha sem excecao", True)
    except ImportError:
        print("  [pulado] cairo ausente neste ambiente")

    # catalogo e shell conhecem o app
    import nura_apps
    check("catalogo tem Jarvis",
          any(e.app_key == "assistant" for e in nura_apps.NURA_APPS))

    if falhas:
        print("FALHAS:", ", ".join(falhas))
        return 1
    print("TODOS OS TESTES PASSARAM")
    return 0


if __name__ == "__main__":
    sys.exit(main())

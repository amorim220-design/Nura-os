#!/usr/bin/env python3
"""Testes do assistente pessoal (Jarvis) — simulados, sem rede/chave.

    python3 test_assistant.py
"""
import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.normpath(os.path.join(_HERE, "..", "v9", "src"))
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


def fake_backlight(td, device="backlight", maximum=4095):
    """Sysfs falso: helper exige <device> <cru 1..max>."""
    root = os.path.join(td, "backlight-root")
    os.makedirs(os.path.join(root, device))
    with open(os.path.join(root, device, "max_brightness"), "w") as f:
        f.write(str(maximum))
    with open(os.path.join(root, device, "brightness"), "w") as f:
        f.write("100")
    return root


def main():
    print("NurArm OS — assistente pessoal (simulado)")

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

    # offline honesto (backlight falso max=4095)
    _bl_td = tempfile.mkdtemp(prefix="nura-bl-")
    bl_root = fake_backlight(_bl_td)
    log = []
    actions = A.Actions(runner=fake_runner_factory(log),
                        status_fn=lambda: "4 nucleos online; 42 C",
                        backlight_root=bl_root)
    off = A.Assistant(cfg={"name": "Jarvis", "api_key": "",
                           "base_url": "https://x", "model": "m",
                           "speak": True},
                      provider=A.Provider({"api_key": ""}),
                      actions=actions)
    r = off.ask("como esta o sistema?")
    check("offline status local", "4 nucleos" in r["texto"]
          and r["fonte"] == "local")
    r = off.ask("brilho 40")
    check("offline brilho via helper <device> <cru> (40% de 4095)",
          log[-1] == ["sudo", "-n", "/usr/bin/nura-brightness",
                      "backlight", "1638"]
          and "40%" in r["texto"], "%r %r" % (log[-1], r["texto"]))
    r = actions.execute("brilho", {"percentual": 0})
    check("brilho 0% vira minimo 1 (helper recusa 0)",
          log[-1][-1] == "1" and r["ok"], repr(log[-1]))
    sem_bl = A.Actions(runner=fake_runner_factory([]),
                       backlight_root=os.path.join(_bl_td, "nada"))
    r = sem_bl.execute("brilho", {"percentual": 50})
    check("sem backlight = indisponivel, sem chamar helper errado",
          not r["ok"] and "backlight" in r["message"])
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
                         status_fn=lambda: "ok",
                         backlight_root=bl_root))
    r = on.ask("ola Jarvis")
    check("online conversa", "ordens" in r["texto"]
          and r["fonte"] == "online")
    r = on.ask("brilho em 70")
    check("online acao validada executa (70% de 4095)",
          log2[-1][-2:] == ["backlight", "2866"]
          and "70%" in r["texto"], repr(log2[-1]))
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
    import tempfile as _tf
    _snd = _tf.mkdtemp(prefix="nura-snd-")
    open(os.path.join(_snd, "pcmC0D0c"), "w").close()
    open(os.path.join(_snd, "pcmC0D0p"), "w").close()
    voice = A.Voice(cfg_on, A.Provider({"api_key": ""}),
                    runner=fake_runner_factory(log3),
                    which=lambda n: "/usr/bin/espeak-ng"
                    if n == "espeak-ng" else None, snd_dir=_snd)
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

    # diagnostico de voz: sem PCM nao finge microfone/fala
    _vazio = _tf.mkdtemp(prefix="nura-snd-vazio-")
    open(os.path.join(_vazio, "timer"), "w").close()
    vd = A.Voice(cfg_on, A.Provider({"api_key": ""}),
                 runner=fake_runner_factory([]),
                 which=lambda n: "/usr/bin/" + n, snd_dir=_vazio,
                 home=_vazio)
    d = vd.diagnose()
    check("diagnostico sem PCM = indisponivel honesto",
          d["microfone"] is False and d["fala"] is False
          and any("PCM de captura" in f for f in d["faltando"]))
    try:
        vd.record()
        check("record sem PCM = erro honesto", False)
    except A.ActionError as exc:
        check("record sem PCM = erro honesto", "PCM" in str(exc))
    try:
        vd.speak("ola")
        check("speak sem PCM = erro honesto", False)
    except A.ActionError as exc:
        check("speak sem PCM = erro honesto", "PCM" in str(exc))
    check("diagnostico texto legivel",
          "indisponivel" in vd.diagnose_text())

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

    # teclado: tocar no campo abre o teclado nativo e registra o
    # Jarvis como alvo; digitar entra no campo; Enter envia e fecha
    # (bug confirmado no aparelho em 17/12/2026)
    class FakeShell(object):
        def __init__(self):
            self.key_focus = None
            self.teclado_aberto = False

        def set_key_focus(self, app):
            self.key_focus = app
            self.teclado_aberto = app is not None

    class FakeKey(object):
        def __init__(self, key):
            self.key = key
            self.text = ""

    class FakeTouch(object):
        def __init__(self, x, y):
            self.x, self.y = x, y

    fake_shell = FakeShell()
    app_kb = A.AssistantApp(shell=fake_shell, assistant=off)
    app_kb._input_rect = (300, 500, 300, 52)
    check("toque fora do campo nao abre teclado",
          app_kb.on_touch(FakeTouch(10, 10)) is False
          and not fake_shell.teclado_aberto)
    check("toque no campo abre teclado e registra alvo",
          app_kb.on_touch(FakeTouch(400, 520)) is True
          and fake_shell.key_focus is app_kb
          and fake_shell.teclado_aberto)
    for tecla in "status":
        app_kb.on_key(FakeKey(tecla))
    app_kb.on_key(FakeKey("BackSpace"))
    app_kb.on_key("s")
    check("digitacao do teclado chega ao campo",
          app_kb.input_text == "status", app_kb.input_text)
    app_kb.on_key(FakeKey("Return"))
    check("Enter envia e fecha o teclado",
          app_kb.input_text == ""
          and app_kb.messages[-2] == ("voce", "status")
          and fake_shell.key_focus is None
          and not fake_shell.teclado_aberto)
    app_kb.on_touch(FakeTouch(400, 520))
    app_kb.on_close()
    check("fechar a janela fecha o teclado",
          fake_shell.key_focus is None
          and not fake_shell.teclado_aberto)

    # catalogo e shell conhecem o app
    import nura_apps
    check("catalogo tem Jarvis",
          any(e.app_key == "assistant" for e in nura_apps.NURA_APPS))

    # Muse como provedor (API de Mensagens, simulada)
    seen = {}
    def anthropic_transport(url, payload, key):
        seen["url"] = url
        seen["system"] = payload.get("system", "")
        return {"content": [{"type": "text",
                             "text": "Boa noite, Johnny. Sistemas "
                                     "nominais."}]}
    cfg_claude = dict(cfg_on, provider="anthropic",
                      base_url="https://api.anthropic.com/v1",
                      model="claude-sonnet-4-5")
    claude = A.Assistant(
        cfg=cfg_claude,
        provider=A.Provider(cfg_claude,
                            transport=anthropic_transport),
        actions=A.Actions(runner=fake_runner_factory([]),
                          status_fn=lambda: "ok"))
    r = claude.ask("relatorio, Jarvis")
    check("Muse responde via /messages",
          seen["url"].endswith("/messages")
          and "nominais" in r["texto"] and "Jarvis" in seen["system"])
    try:
        A.Provider(cfg_claude).synthesize("ola", "/tmp/x.mp3")
        check("Muse sem TTS = honesto", False)
    except A.ConfigError:
        check("Muse sem TTS = honesto", True)

    # monitor, autocorrecao permitida e ideias (simulados)
    with tempfile.TemporaryDirectory() as td:
        log_path = os.path.join(td, "admin.log")
        admin_log = A.AdminLog(path=log_path)
        reiniciados = set()
        def svc_runner(argv, timeout=10.0, stdin_text=None):
            if argv[:2] == ["systemctl", "is-active"]:
                ativo = "nura-shell" in argv[2] or \
                    argv[2] in reiniciados
                return (0, "active") if ativo else (3, "inactive")
            if argv[:2] == ["systemctl", "restart"]:
                reiniciados.add(argv[2])
            log.append(list(argv))
            return 0, ""
        monitor = A.Monitor(runner=svc_runner, log=admin_log)
        snap = monitor.sample()
        check("monitor coleta e alerta servico caido",
              any("nura-wake" in a for a in monitor.alerts))
        healer = A.SelfHeal(runner=svc_runner, log=admin_log, home=td,
                            backlight_root=bl_root)
        r = healer.run("reiniciar_servico", {"servico": "nura-wake"})
        check("restart so diz reiniciado com is-active=active",
              r["ok"] and "ativo" in r["message"]
              and os.path.isfile(log_path)
              and "autocorrecao" in open(log_path).read())
        def runner_nao_sobe(argv, timeout=10.0, stdin_text=None):
            if argv[:2] == ["systemctl", "is-active"]:
                return 3, "inactive"
            return 0, ""
        r = A.SelfHeal(runner=runner_nao_sobe, log=admin_log,
                       home=td).run("reiniciar_servico",
                                    {"servico": "nura-protected"})
        check("restart sem prova nao afirma reiniciado",
              not r["ok"] and "nao provei" in r["message"],
              r["message"])
        def runner_recusa(argv, timeout=10.0, stdin_text=None):
            return 5, "Unit nura-protected.service not found."
        r = A.SelfHeal(runner=runner_recusa, log=admin_log,
                       home=td).run("reiniciar_servico",
                                    {"servico": "nura-protected"})
        check("restart rc!=0 diz NAO reiniciou com motivo",
              not r["ok"] and "NAO reiniciou" in r["message"]
              and "not found" in r["message"], r["message"])
        log_bl = []
        r = A.SelfHeal(runner=fake_runner_factory(log_bl),
                       log=admin_log, home=td,
                       backlight_root=bl_root).run(
                           "reaplicar_brilho", {"percentual": 50})
        check("reaplicar_brilho usa <device> <cru>",
              r["ok"] and log_bl[-1][-2:] == ["backlight", "2048"],
              repr(log_bl))
        try:
            healer.run("reiniciar_servico", {"servico": "sshd"})
            check("servico fora da lista recusado", False)
        except A.ActionError:
            check("servico fora da lista recusado", True)
        try:
            healer.run("apagar_tudo", {})
            check("autocorrecao fora da lista recusada", False)
        except A.ActionError:
            check("autocorrecao fora da lista recusada", True)
        os.makedirs(os.path.join(td, ".cache", "nura"))
        open(os.path.join(td, ".cache", "nura", "x.tmp"), "w").close()
        r = healer.run("limpar_cache")
        check("limpar cache confinado", r["ok"] and "1 arquivos"
              in r["message"])
        ideas = A.propose_ideas(snap)
        check("ideias sao propostas", bool(ideas))

    if falhas:
        print("FALHAS:", ", ".join(falhas))
        return 1
    print("TODOS OS TESTES PASSARAM")
    return 0


if __name__ == "__main__":
    sys.exit(main())

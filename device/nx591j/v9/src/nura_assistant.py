#!/usr/bin/env python3
"""NurArm OS — assistente pessoal do desktop (estilo Jarvis).

Conversa por texto e voz (push-to-talk), responde em painel visual e
falando (TTS), e executa acoes do sistema SOMENTE pelas fronteiras
seguras existentes:

    abrir app        catalogo interno / .desktop via shell.launch
                     (sem shell, ver nura_shell._parse_launch)
    brilho           helper sudo estreito /usr/bin/nura-brightness
    carga            /usr/bin/nura-charge-control (tomada/desligar)
    energia          /usr/bin/nura-power reboot/poweroff (confirmacao)
    espelhar na TV   servico LD36 em /run/nura/ld36-live.sock
                     (status/start/stop; ausente = indisponivel real)
    arquivos         listagem confinada a pasta do usuario
    status           CPU/temperatura/bateria/rede (somente leitura)

Nunca shell livre, nunca sudo geral. Acao destrutiva exige
confirmacao explicita do usuario; o modelo de IA apenas PROPOE a
acao (JSON validado contra o registro), quem executa e este modulo.

Provedor de IA: endpoint compativel com OpenAI (chat completions),
configuravel, com chave guardada NO APARELHO em arquivo 0600 fora do
repositorio. Sem chave/rede, o assistente degrada honestamente para
comandos locais (status, hora, brilho, abrir app, ajuda) e diz isso.

Voz: STT/TTS por API configuravel (mesmo provedor, endpoints
/audio/transcriptions e /audio/speech) ou ferramentas locais quando
presentes (whisper.cpp, piper, espeak-ng), sempre argv fixo e texto
por stdin/arquivo temporario privado. Push-to-talk grava com arecord
argv fixo. Wake word ("Jarvis") e etapa documentada em
docs/ASSISTENTE.md, nao implementada: sem modelo local validado no
aparelho, escuta continua seria promessa falsa e custo de bateria.

Nome e personalidade configuraveis; padrao "Jarvis", pt-BR,
prestativo e espirituoso, sem copiar personagem de ninguem.

Administrador do sistema (pedido do Johnny): o provedor padrao e o
Muse (API Anthropic, chave no aparelho 0600; a conexao e do NurArm
para a API, iniciada pelo aparelho — nao e acesso remoto ao
aparelho). Monitor continuo de desempenho com alertas no painel,
autocorrecao SOMENTE de lista permitida e reversivel, tudo logado,
e ideias de melhoria como propostas para o Johnny aprovar — nunca
aplicadas sozinhas. Limites em docs/ASSISTENTE.md.
"""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from nura_window import App
except Exception:                                    # pragma: no cover
    App = object

try:
    import nura_log
except Exception:                                    # pragma: no cover
    nura_log = None

# --------------------------------------------------------------------
# configuracao
# --------------------------------------------------------------------

CONFIG_PATHS = (
    os.path.expanduser("~/.config/nura/assistant.json"),
    "/etc/nura/assistant.json",
)
DEFAULT_NAME = "Jarvis"
DEFAULT_PROVIDER = "anthropic"   # Muse, pedido do Johnny
DEFAULT_BASE_URL = "https://api.anthropic.com/v1"
DEFAULT_MODEL = "claude-sonnet-4-5"
LD36_SOCKET = "/run/nura/ld36-live.sock"
MAX_HISTORY = 12
MAX_TEXT = 4000

PERSONALITY = (
    "Voce e {name}, o assistente pessoal do NurArm OS, o computador "
    "desktop do Johnny feito de um celular reaproveitado. Responda em "
    "portugues brasileiro, prestativo, direto e com humor leve, como "
    "um mordomo tecnologico de confianca. Seja breve: respostas serao "
    "lidas em voz alta. Quando o pedido envolver uma acao do sistema, "
    "responda SOMENTE com JSON no formato "
    "{{\"resposta\": \"texto curto\", \"acao\": {{\"nome\": \"...\", "
    "\"args\": {{}}}}}} usando apenas as acoes listadas. Sem acao, "
    "responda texto normal. Nunca invente estado do sistema: para "
    "status, use a acao status_sistema. Acoes destrutivas serao "
    "confirmadas pelo usuario antes de executar."
)


class ConfigError(Exception):
    pass


def _check_private(path):
    """Arquivo de segredo precisa ser 0600 (ou mais restrito)."""
    st = os.stat(path)
    if st.st_mode & 0o077:
        raise ConfigError(
            "%s precisa ter permissao 0600 (atual %03o); "
            "corrija com chmod 600" % (path, st.st_mode & 0o777))


def load_config(paths=CONFIG_PATHS, environ=None):
    """Le a configuracao do assistente. Nunca exige chave no repo.

    Formato (JSON, arquivo 0600 se contiver chave):
      {"name": "Jarvis", "base_url": "https://...", "model": "...",
       "api_key": "...",            # ou "api_key_file": "/caminho"
       "tts_model": "...", "tts_voice": "...", "stt_model": "...",
       "speak": true}
    Variavel NURA_ASSISTANT_API_KEY tem prioridade sobre o arquivo.
    """
    environ = os.environ if environ is None else environ
    cfg = {"name": DEFAULT_NAME, "provider": DEFAULT_PROVIDER,
           "base_url": DEFAULT_BASE_URL,
           "model": DEFAULT_MODEL, "api_key": "",
           "tts_model": "tts-1", "tts_voice": "alloy",
           "stt_model": "whisper-1", "speak": True,
           "config_path": None}
    for path in paths:
        if path and os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ConfigError("configuracao invalida em %s" % path)
            if data.get("api_key"):
                _check_private(path)
            for key in cfg:
                if key in data and data[key] is not None:
                    cfg[key] = data[key]
            cfg["config_path"] = path
            key_file = data.get("api_key_file")
            if key_file and not cfg["api_key"]:
                _check_private(key_file)
                with open(key_file, "r", encoding="utf-8") as f:
                    cfg["api_key"] = f.read().strip()
            break
    env_key = (environ.get("NURA_ASSISTANT_API_KEY", "")
               or environ.get("ANTHROPIC_API_KEY", ""))
    if env_key:
        cfg["api_key"] = env_key
    cfg["name"] = str(cfg["name"] or DEFAULT_NAME)[:40]
    cfg["base_url"] = str(cfg["base_url"]).rstrip("/")
    return cfg


# --------------------------------------------------------------------
# provedor de IA (compativel com OpenAI) — transporte injetavel
# --------------------------------------------------------------------

def _http_json(url, payload, api_key, timeout=30.0):
    headers = {"Content-Type": "application/json"}
    if "anthropic.com" in url:
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class Provider(object):
    """Cliente minimo de chat/STT/TTS. Sem chave = offline honesto."""

    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        self.transport = transport or _http_json

    @property
    def online(self):
        return bool(self.cfg.get("api_key"))

    @property
    def kind(self):
        return str(self.cfg.get("provider") or "openai").lower()

    def chat(self, messages):
        if not self.online:
            raise ConfigError("sem chave de API configurada")
        if self.kind == "anthropic":
            # API de Mensagens do Muse. A conexao parte DO APARELHO
            # para a API; nao e acesso remoto de ninguem ao NurArm.
            system = "\n".join(m["content"] for m in messages
                                 if m["role"] == "system")
            convo = [m for m in messages if m["role"] != "system"]
            data = self.transport(
                self.cfg["base_url"] + "/messages",
                {"model": self.cfg["model"], "max_tokens": 1024,
                 "system": system, "messages": convo},
                self.cfg["api_key"])
            blocks = data.get("content") or []
            return "".join(b.get("text", "") for b in blocks
                           if isinstance(b, dict))
        data = self.transport(
            self.cfg["base_url"] + "/chat/completions",
            {"model": self.cfg["model"], "messages": messages,
             "temperature": 0.6},
            self.cfg["api_key"])
        return data["choices"][0]["message"]["content"]

    def transcribe(self, wav_path):
        """STT via API (multipart). Retorna texto ou levanta."""
        if self.kind == "anthropic":
            raise ConfigError("Muse nao oferece STT; use whisper.cpp "
                              "local ou provedor de voz separado")
        if not self.online:
            raise ConfigError("sem chave de API configurada")
        boundary = "nura-assistant-%d" % int(time.time())
        with open(wav_path, "rb") as f:
            audio = f.read()
        body = b""
        for field, value in (("model", self.cfg["stt_model"]),
                             ("language", "pt")):
            body += ("--%s\r\nContent-Disposition: form-data; "
                     "name=\"%s\"\r\n\r\n%s\r\n"
                     % (boundary, field, value)).encode("utf-8")
        body += ("--%s\r\nContent-Disposition: form-data; "
                 "name=\"file\"; filename=\"voz.wav\"\r\n"
                 "Content-Type: audio/wav\r\n\r\n"
                 % boundary).encode("utf-8")
        body += audio + ("\r\n--%s--\r\n" % boundary).encode("utf-8")
        req = urllib.request.Request(
            self.cfg["base_url"] + "/audio/transcriptions", data=body,
            headers={"Content-Type":
                     "multipart/form-data; boundary=" + boundary,
                     "Authorization": "Bearer " + self.cfg["api_key"]},
            method="POST")
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            return json.loads(resp.read().decode("utf-8"))["text"]

    def synthesize(self, text, out_path):
        """TTS via API. Grava audio em out_path."""
        if self.kind == "anthropic":
            raise ConfigError("Muse nao oferece TTS; use espeak-ng/"
                              "piper local ou provedor de voz separado")
        if not self.online:
            raise ConfigError("sem chave de API configurada")
        req = urllib.request.Request(
            self.cfg["base_url"] + "/audio/speech",
            data=json.dumps({"model": self.cfg["tts_model"],
                             "voice": self.cfg["tts_voice"],
                             "input": text[:MAX_TEXT]}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.cfg["api_key"]},
            method="POST")
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            audio = resp.read()
        with open(out_path, "wb") as f:
            f.write(audio)
        return out_path


# --------------------------------------------------------------------
# acoes permitidas — registro fechado, validacao, confirmacao
# --------------------------------------------------------------------

def _default_runner(argv, timeout=10.0, stdin_text=None):
    proc = subprocess.run(argv, timeout=timeout, shell=False,
                          input=(stdin_text.encode("utf-8")
                                 if stdin_text is not None else None),
                          stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def _read_int(path):
    try:
        with open(path, "r") as f:
            return int(f.read().strip())
    except Exception:
        return None


def system_status(root="/sys", proc="/proc"):
    """Status somente leitura: CPU online, temperatura, RAM, rede."""
    cpus = 0
    cpu_dir = os.path.join(root, "devices/system/cpu")
    try:
        for name in os.listdir(cpu_dir):
            if re.match(r"cpu\d+$", name):
                online = _read_int(os.path.join(cpu_dir, name, "online"))
                if online is None or online == 1:
                    cpus += 1
    except OSError:
        pass
    temps = []
    thermal = os.path.join(root, "class/thermal")
    try:
        for name in os.listdir(thermal):
            if name.startswith("thermal_zone"):
                milli = _read_int(os.path.join(thermal, name, "temp"))
                if milli is not None:
                    temps.append(milli / 1000.0)
    except OSError:
        pass
    mem_total = mem_avail = None
    try:
        with open(os.path.join(proc, "meminfo")) as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1]) // 1024
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1]) // 1024
    except Exception:
        pass
    battery = None
    ps_dir = os.path.join(root, "class/power_supply")
    try:
        for name in sorted(os.listdir(ps_dir)):
            try:
                with open(os.path.join(ps_dir, name, "type")) as fh:
                    if fh.read().strip().lower() != "battery":
                        continue
            except OSError:
                continue
            cap = _read_int(os.path.join(ps_dir, name, "capacity"))
            if cap is not None and 0 <= cap <= 100:
                battery = cap
                break
    except OSError:
        pass
    if battery is None:
        # No Nubia o power_supply vem vazio; a fonte real e o fuel
        # gauge PMI8950 (mesma leitura do sysinfo/controlcenter).
        try:
            from nura_sysinfo import pmi8950_battery_capacity
            battery = pmi8950_battery_capacity(root)
        except Exception:
            battery = None
    parts = []
    if cpus:
        parts.append("%d nucleos online" % cpus)
    if temps:
        parts.append("temperatura maxima %.0f C" % max(temps))
    if mem_total:
        parts.append("RAM %d MB, %s MB livres"
                     % (mem_total, mem_avail if mem_avail is not None
                        else "?"))
    parts.append("bateria %s" % ("%d%%" % battery if battery is not None
                                 else "sem leitura"))
    return "; ".join(parts) if parts else "status indisponivel"


BACKLIGHT_ROOT = "/sys/class/backlight"
BRIGHTNESS_HELPER = "/usr/bin/nura-brightness"


def find_backlight(root=BACKLIGHT_ROOT):
    """(device, max_brightness) do primeiro backlight real, ou None.

    O helper /usr/bin/nura-brightness exige <device> <valor cru
    1..max> (mesmo contrato do Control Center e do wake); chamar
    so com o percentual era recusado sempre (CANDW).
    """
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return None
    for name in names:
        maximum = _read_int(os.path.join(root, name,
                                         "max_brightness"))
        if maximum and maximum > 0 and os.path.isfile(
                os.path.join(root, name, "brightness")):
            return name, maximum
    return None


def set_brightness(runner, percent, root=BACKLIGHT_ROOT):
    """Brilho percentual via helper estreito. Dict ok/message.

    Percentual vira valor cru do painel (0% = minimo 1: o helper
    recusa 0 e apagar o painel nao e o pedido). Sem backlight
    exposto, diz isso em vez de chamar o helper errado.
    """
    found = find_backlight(root)
    if not found:
        return {"ok": False,
                "message": "Nenhum backlight em %s; brilho "
                           "indisponivel neste aparelho." % root}
    device, maximum = found
    target = max(1, min(maximum,
                        int(round(maximum * percent / 100.0))))
    rc, out = runner(["sudo", "-n", BRIGHTNESS_HELPER, device,
                      str(target)])
    if rc != 0:
        detalhe = " ".join(str(out or "").split())[:120]
        return {"ok": False,
                "message": "helper de brilho recusou %s=%d (rc=%d%s)"
                           % (device, target, rc,
                              ": " + detalhe if detalhe else "")}
    return {"ok": True,
            "message": "Brilho em %d%% (%s=%d de %d)."
                       % (percent, device, target, maximum)}


class ActionError(Exception):
    pass


class Actions(object):
    """Registro fechado de acoes. O modelo propoe; aqui valida."""

    # nome -> (descricao, destrutiva)
    REGISTRY = {
        "status_sistema": ("CPU, temperatura, RAM e bateria", False),
        "abrir_app": ("abrir aplicativo do catalogo pelo nome", False),
        "brilho": ("ajustar brilho 0-100", False),
        "espelhar_tv": ("iniciar/parar espelhamento LD36 na TV", False),
        "listar_arquivos": ("listar pasta do usuario", False),
        "monitor": ("desempenho e alertas do sistema", False),
        "autocorrecao": ("correcao permitida e reversivel", False),
        "ideias": ("propostas de melhoria para aprovacao", False),
        "carga": ("ligar/desligar carga da bateria", True),
        "energia": ("reiniciar ou desligar o aparelho", True),
    }

    def __init__(self, shell=None, runner=None, ld36_socket=LD36_SOCKET,
                 home=None, status_fn=None, monitor=None, healer=None,
                 backlight_root=BACKLIGHT_ROOT):
        self.backlight_root = backlight_root
        self.monitor = monitor
        self.healer = healer
        self.shell = shell
        self.runner = runner or _default_runner
        self.ld36_socket = ld36_socket
        self.home = home or os.path.expanduser("~")
        self.status_fn = status_fn or system_status

    def describe(self):
        return "; ".join("%s (%s%s)" % (n, d, ", exige confirmacao"
                                        if dest else "")
                         for n, (d, dest) in sorted(self.REGISTRY.items()))

    def execute(self, name, args=None, confirmed=False):
        args = args or {}
        if name not in self.REGISTRY:
            raise ActionError("acao desconhecida: %s" % name)
        if not isinstance(args, dict):
            raise ActionError("args invalidos para %s" % name)
        _desc, destructive = self.REGISTRY[name]
        if destructive and not confirmed:
            return {"ok": False, "needs_confirmation": True,
                    "message": "Acao '%s' precisa da sua confirmacao."
                               % name}
        handler = getattr(self, "_act_" + name)
        return handler(args)

    # -- implementacoes (argv fixo, sem shell) ----------------------
    def _act_status_sistema(self, args):
        return {"ok": True, "message": self.status_fn()}

    def _act_abrir_app(self, args):
        nome = str(args.get("nome", "")).strip()
        if not nome or len(nome) > 80:
            raise ActionError("nome de aplicativo invalido")
        if self.shell is None:
            return {"ok": False,
                    "message": "desktop indisponivel para abrir apps"}
        try:
            import nura_apps
            entries = nura_apps.catalog()
        except Exception:
            entries = []
        alvo = _normalize(nome)
        for entry in entries:
            if _normalize(entry.name) == alvo or \
                    _normalize(getattr(entry, "app_key", "") or "") == alvo:
                if getattr(entry, "nura", False):
                    self.shell.open_app(entry.app_key)
                elif entry.exec_cmd:
                    self.shell.launch(entry.exec_cmd)
                else:
                    return {"ok": False,
                            "message": "%s sem comando de abertura"
                                       % entry.name}
                return {"ok": True, "message": "Abrindo %s." % entry.name}
        return {"ok": False,
                "message": "Nao encontrei o aplicativo '%s'." % nome}

    def _act_brilho(self, args):
        try:
            percent = int(args.get("percentual"))
        except (TypeError, ValueError):
            raise ActionError("percentual de brilho invalido")
        if not 0 <= percent <= 100:
            raise ActionError("brilho fora de 0-100")
        return set_brightness(self.runner, percent,
                              root=self.backlight_root)

    def _act_espelhar_tv(self, args):
        comando = str(args.get("comando", "status")).strip().lower()
        if comando not in ("status", "start", "stop"):
            raise ActionError("comando LD36 invalido")
        if not os.path.exists(self.ld36_socket):
            return {"ok": False,
                    "message": "servico de espelhamento nao esta "
                               "instalado/rodando neste aparelho"}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(5.0)
                s.connect(self.ld36_socket)
                s.sendall((comando + "\n").encode("utf-8"))
                data = s.recv(4096).decode("utf-8", "replace").strip()
        except OSError as exc:
            return {"ok": False,
                    "message": "servico LD36 nao respondeu: %s" % exc}
        return {"ok": True, "message": "TV: %s" % (data or comando)}

    def _act_listar_arquivos(self, args):
        rel = str(args.get("pasta", "")).strip()
        base = os.path.realpath(self.home)
        target = os.path.realpath(os.path.join(base, rel))
        if target != base and not target.startswith(base + os.sep):
            raise ActionError("pasta fora da area do usuario")
        try:
            names = sorted(os.listdir(target))[:50]
        except OSError as exc:
            return {"ok": False, "message": "nao consegui listar: %s"
                                            % exc}
        return {"ok": True,
                "message": ", ".join(names) if names else "(vazia)"}

    def _act_monitor(self, args):
        if self.monitor is None:
            return {"ok": False, "message": "monitor indisponivel"}
        self.monitor.sample()
        return {"ok": True, "message": self.monitor.summary()}

    def _act_autocorrecao(self, args):
        if self.healer is None:
            return {"ok": False,
                    "message": "autocorrecao indisponivel"}
        return self.healer.run(str(args.get("correcao", "")), args)

    def _act_ideias(self, args):
        if self.monitor is None:
            return {"ok": False, "message": "monitor indisponivel"}
        snap = self.monitor.sample()
        ideas = propose_ideas(snap)
        return {"ok": True,
                "message": "Propostas (nada aplicado sem sua "
                           "aprovacao): " + " | ".join(ideas)}

    def _act_carga(self, args):
        comando = str(args.get("comando", "")).strip().lower()
        if comando not in ("tomada", "desligar"):
            raise ActionError("comando de carga invalido")
        rc, _out = self.runner(
            ["sudo", "-n", "/usr/bin/nura-charge-control", comando])
        return {"ok": rc == 0,
                "message": "Carga: %s (rc=%d)" % (comando, rc)}

    def _act_energia(self, args):
        comando = str(args.get("comando", "")).strip().lower()
        if comando not in ("reboot", "poweroff"):
            raise ActionError("comando de energia invalido")
        rc, _out = self.runner(
            ["sudo", "-n", "/usr/bin/nura-power", comando])
        return {"ok": rc == 0,
                "message": "Energia: %s (rc=%d)" % (comando, rc)}


def _normalize(text):
    text = unicodedata.normalize("NFKD", str(text).lower())
    return "".join(c for c in text if not unicodedata.combining(c)).strip()


# --------------------------------------------------------------------
# voz: push-to-talk, STT e TTS com fallback local honesto
# --------------------------------------------------------------------

class Voice(object):
    def __init__(self, cfg, provider, runner=None, which=None,
                 snd_dir="/dev/snd", home=None):
        self.cfg = cfg
        self.provider = provider
        self.runner = runner or _default_runner
        self.which = which or _which
        self.snd_dir = snd_dir
        self.home = home or os.path.expanduser("~")

    def _pcm(self, kind):
        # kind: "c" captura, "p" reproducao (pcmC0D0c / pcmC0D0p)
        try:
            names = os.listdir(self.snd_dir)
        except OSError:
            return []
        return sorted(n for n in names
                      if n.startswith("pcm") and n.endswith(kind))

    def diagnose(self):
        """Diagnostico somente leitura da voz: PCM e ferramentas.

        Nunca finge: sem PCM de captura nao ha microfone, sem PCM de
        reproducao nao ha fala, mesmo com os pacotes instalados.
        """
        cap, play = self._pcm("c"), self._pcm("p")
        whisper_model = os.path.join(
            self.home, ".local/share/nura/whisper.bin")
        piper_model = os.path.join(
            self.home, ".local/share/nura/piper.onnx")
        d = {
            "pcm_captura": cap, "pcm_reproducao": play,
            "arecord": bool(self.which("arecord")),
            "aplay": bool(self.which("aplay")),
            "whisper_cli": bool(self.which("whisper-cli")),
            "whisper_modelo": os.path.isfile(whisper_model),
            "espeak_ng": bool(self.which("espeak-ng")),
            "piper": bool(self.which("piper")),
            "piper_modelo": os.path.isfile(piper_model),
        }
        d["microfone"] = bool(cap and d["arecord"])
        d["stt_local"] = bool(d["whisper_cli"] and d["whisper_modelo"])
        d["fala"] = bool(play and (d["espeak_ng"] or
                                   (d["piper"] and d["piper_modelo"]
                                    and d["aplay"])))
        faltando = []
        if not cap:
            faltando.append("PCM de captura (kernel/ADSP/codec)")
        if not play:
            faltando.append("PCM de reproducao (kernel/ADSP/codec)")
        if not d["arecord"] or not d["aplay"]:
            faltando.append("alsa-utils (arecord/aplay)")
        if not d["stt_local"]:
            faltando.append("whisper-cli + modelo em "
                            "~/.local/share/nura/whisper.bin")
        if not (d["espeak_ng"] or (d["piper"] and d["piper_modelo"])):
            faltando.append("espeak-ng ou piper + modelo pt-BR")
        d["faltando"] = faltando
        return d

    def diagnose_text(self):
        d = self.diagnose()
        linhas = [
            "microfone: %s" % ("pronto" if d["microfone"]
                               else "indisponivel"),
            "reconhecimento local (STT): %s"
            % ("pronto" if d["stt_local"] else "indisponivel"),
            "fala local (TTS): %s" % ("pronta" if d["fala"]
                                      else "indisponivel"),
        ]
        if d["faltando"]:
            linhas.append("falta: " + "; ".join(d["faltando"]))
        return "\n".join(linhas)

    def record(self, seconds=6, out_path=None):
        """Push-to-talk: grava arecord argv fixo em arquivo privado."""
        if not self.which("arecord"):
            raise ActionError("arecord nao encontrado; microfone "
                              "indisponivel neste aparelho")
        if not self._pcm("c"):
            raise ActionError("sem PCM de captura em /dev/snd; "
                              "microfone nao existe para o sistema "
                              "(kernel/ADSP/codec), pacote nao resolve")
        seconds = max(1, min(30, int(seconds)))
        fd, path = tempfile.mkstemp(prefix="nura-voz-", suffix=".wav")
        os.close(fd)
        os.chmod(path, 0o600)
        rc, _out = self.runner(
            ["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1",
             "-d", str(seconds), path], timeout=seconds + 10)
        if rc != 0:
            raise ActionError("gravacao falhou (rc=%d)" % rc)
        return path

    def transcribe(self, wav_path):
        if self.provider.online:
            try:
                return self.provider.transcribe(wav_path)
            except ConfigError:
                pass          # ex.: Muse sem STT -> tenta local
        if self.which("whisper-cli"):
            rc, out = self.runner(
                ["whisper-cli", "-m",
                 os.path.join(self.home, ".local/share/nura/whisper.bin"),
                 "-l", "pt", "-nt", "-f", wav_path], timeout=120)
            if rc == 0 and out.strip():
                return out.strip()
        raise ActionError("sem STT disponivel: configure a chave da "
                          "API ou instale whisper.cpp local")

    def speak(self, text):
        """Fala o texto. Retorna o caminho usado ou levanta."""
        text = str(text)[:MAX_TEXT]
        if self.provider.online and \
                getattr(self.provider, "kind", "") != "anthropic":
            fd, path = tempfile.mkstemp(prefix="nura-tts-",
                                        suffix=".mp3")
            os.close(fd)
            os.chmod(path, 0o600)
            try:
                self.provider.synthesize(text, path)
                player = self.which("mpv") or self.which("ffplay")
                if not player:
                    raise ActionError("sem tocador de audio (mpv/ffplay)")
                rc, _out = self.runner([player, "-q", path]
                                       if "mpv" in player else
                                       [player, "-nodisp", "-autoexit",
                                        path], timeout=120)
                if rc != 0:
                    raise ActionError("tocador falhou (rc=%d)" % rc)
                return "api"
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass
        if not self._pcm("p"):
            raise ActionError("sem PCM de reproducao em /dev/snd; "
                              "fala nao existe para o sistema "
                              "(kernel/ADSP/codec), pacote nao resolve")
        piper_model = os.path.join(
            self.home, ".local/share/nura/piper.onnx")
        if self.which("piper") and self.which("aplay") and \
                os.path.isfile(piper_model):
            fd, wav = tempfile.mkstemp(prefix="nura-piper-",
                                       suffix=".wav")
            os.close(fd)
            os.chmod(wav, 0o600)
            try:
                rc, _out = self.runner(
                    ["piper", "--model", piper_model,
                     "--output_file", wav],
                    timeout=60, stdin_text=text)
                if rc == 0:
                    rc, _out = self.runner(["aplay", "-q", wav],
                                           timeout=60)
                if rc == 0:
                    return "piper"
            finally:
                try:
                    os.unlink(wav)
                except OSError:
                    pass
        if self.which("espeak-ng"):
            rc, _out = self.runner(
                ["espeak-ng", "-v", "pt-br", "--stdin"], timeout=60,
                stdin_text=text)
            if rc == 0:
                return "espeak-ng"
        raise ActionError("sem TTS disponivel: configure a chave da "
                          "API ou instale espeak-ng/piper")


def _which(name):
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None



# --------------------------------------------------------------------
# administrador: monitor continuo, autocorrecao permitida, ideias
# --------------------------------------------------------------------

MONITORED_SERVICES = ("nura-shell", "nura-wake", "nura-ld36",
                      "nura-protected")
# Autocorrecao: SOMENTE esta lista, tudo reversivel e logado.
SELF_HEAL_ALLOWED = ("reiniciar_servico", "limpar_cache",
                     "reaplicar_brilho")
TEMP_ALERT_C = 60.0
LOAD_ALERT = 6.0
MEM_FREE_ALERT_MB = 256


class AdminLog(object):
    """Registro append-only das acoes administrativas (JSONL)."""

    def __init__(self, path=None, own_log=None):
        self.path = path or os.path.expanduser(
            "~/.local/state/nura/assistant-admin.log")
        # Log proprio do servico (padrao LD36): /run/nura/assistant.log
        # 0640 grupo dev, teto e carimbo monotonico via nura_log.
        # own_log="" desliga; None usa o padrao so no caminho real
        # (path customizado de teste nao escreve em /run).
        self.own_log = own_log if own_log is not None else (
            None if path is None else "")
        self.entries = []

    def record(self, kind, detail):
        # ts de parede nasce errado no aparelho (07/11 na CANDW);
        # mono (boot) e o carimbo que ordena os eventos.
        entry = {"ts": int(time.time()),
                 "mono": round(nura_log.monotonic(), 1)
                 if nura_log is not None else None,
                 "kind": kind, "detail": str(detail)[:500]}
        if nura_log is not None and self.own_log != "":
            nura_log.write_log(
                "assistant", "%s: %s" % (kind, entry["detail"]),
                path=self.own_log)
        self.entries.append(entry)
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT
                         | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass                      # log em memoria continua valendo
        return entry


class Monitor(object):
    """Coleta desempenho e gera alertas. Somente leitura."""

    def __init__(self, runner=None, root="/sys", proc="/proc",
                 log=None):
        self.runner = runner or _default_runner
        self.root = root
        self.proc = proc
        self.log = log or AdminLog()
        self.history = []
        self.alerts = []

    def sample(self):
        load = None
        try:
            with open(os.path.join(self.proc, "loadavg")) as f:
                load = float(f.read().split()[0])
        except Exception:
            pass
        temps = []
        thermal = os.path.join(self.root, "class/thermal")
        try:
            for name in os.listdir(thermal):
                if name.startswith("thermal_zone"):
                    milli = _read_int(os.path.join(thermal, name,
                                                   "temp"))
                    if milli is not None:
                        temps.append(milli / 1000.0)
        except OSError:
            pass
        mem_avail = None
        try:
            with open(os.path.join(self.proc, "meminfo")) as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        mem_avail = int(line.split()[1]) // 1024
        except Exception:
            pass
        services = {}
        for svc in MONITORED_SERVICES:
            try:
                rc, out = self.runner(
                    ["systemctl", "is-active", svc + ".service"],
                    timeout=5.0)
                services[svc] = out.strip() or ("ativo" if rc == 0
                                                else "inativo")
            except Exception:
                services[svc] = "desconhecido"
        snap = {"ts": int(time.time()), "load": load,
                "temp_max_c": max(temps) if temps else None,
                "mem_avail_mb": mem_avail, "services": services}
        self.history.append(snap)
        self.history = self.history[-120:]
        self.alerts = self._alerts_for(snap)
        for alert in self.alerts:
            self.log.record("alerta", alert)
        return snap

    def _alerts_for(self, snap):
        alerts = []
        if snap["temp_max_c"] is not None and \
                snap["temp_max_c"] >= TEMP_ALERT_C:
            alerts.append("temperatura alta: %.0f C"
                          % snap["temp_max_c"])
        if snap["load"] is not None and snap["load"] >= LOAD_ALERT:
            alerts.append("carga alta: %.1f" % snap["load"])
        if snap["mem_avail_mb"] is not None and \
                snap["mem_avail_mb"] < MEM_FREE_ALERT_MB:
            alerts.append("memoria livre baixa: %d MB"
                          % snap["mem_avail_mb"])
        for svc, state in sorted(snap["services"].items()):
            if state not in ("active", "ativo", "desconhecido"):
                alerts.append("servico %s: %s" % (svc, state))
        return alerts

    def summary(self):
        snap = self.history[-1] if self.history else self.sample()
        parts = []
        if snap["load"] is not None:
            parts.append("carga %.1f" % snap["load"])
        if snap["temp_max_c"] is not None:
            parts.append("temp %.0f C" % snap["temp_max_c"])
        if snap["mem_avail_mb"] is not None:
            parts.append("%d MB livres" % snap["mem_avail_mb"])
        texto = "Monitor: " + ("; ".join(parts) or "sem dados")
        if self.alerts:
            texto += ". Alertas: " + "; ".join(self.alerts)
        else:
            texto += ". Sem alertas."
        return texto


class SelfHeal(object):
    """Autocorrecao restrita: lista permitida, reversivel, logada."""

    def __init__(self, runner=None, log=None, home=None,
                 backlight_root=BACKLIGHT_ROOT):
        self.runner = runner or _default_runner
        self.log = log or AdminLog()
        self.home = home or os.path.expanduser("~")
        self.backlight_root = backlight_root

    def run(self, name, args=None):
        args = args or {}
        if name not in SELF_HEAL_ALLOWED:
            raise ActionError("autocorrecao nao permitida: %s" % name)
        if name == "reiniciar_servico":
            svc = str(args.get("servico", "")).strip()
            if svc not in MONITORED_SERVICES:
                raise ActionError("servico fora da lista: %s" % svc)
            rc, out = self.runner(
                ["systemctl", "restart", svc + ".service"],
                timeout=30.0)
            if rc != 0:
                # Nao dizer "reiniciado" sem prova: unidade pode
                # nem existir como servico systemd neste aparelho
                # (ex.: nura-protected roda fora do systemd).
                detalhe = " ".join(str(out or "").split())[:120]
                result = {"ok": False,
                          "message": "Servico %s NAO reiniciou: "
                                     "systemctl restart rc=%d%s"
                                     % (svc, rc,
                                        ": " + detalhe
                                        if detalhe else "")}
            else:
                rc2, out2 = self.runner(
                    ["systemctl", "is-active", svc + ".service"],
                    timeout=5.0)
                estado = " ".join(str(out2 or "").split())[:60]
                if rc2 == 0 and estado == "active":
                    result = {"ok": True,
                              "message": "Servico %s reiniciado e "
                                         "ativo (is-active=active)"
                                         % svc}
                else:
                    result = {"ok": False,
                              "message": "restart de %s retornou "
                                         "rc=0, mas nao provei "
                                         "ativo (is-active=%s, "
                                         "rc=%d); nao afirmo que "
                                         "reiniciou"
                                         % (svc, estado or "?",
                                            rc2)}
        elif name == "limpar_cache":
            cache = os.path.join(self.home, ".cache", "nura")
            removed = 0
            if os.path.isdir(cache):
                for entry in os.listdir(cache):
                    path = os.path.join(cache, entry)
                    if os.path.isfile(path):
                        try:
                            os.unlink(path)
                            removed += 1
                        except OSError:
                            pass
            result = {"ok": True,
                      "message": "Cache do NurArm limpo (%d arquivos)"
                                 % removed}
        else:                                   # reaplicar_brilho
            try:
                percent = int(args.get("percentual", 50))
            except (TypeError, ValueError):
                raise ActionError("percentual invalido")
            if not 0 <= percent <= 100:
                raise ActionError("brilho fora de 0-100")
            result = set_brightness(self.runner, percent,
                                    root=self.backlight_root)
            if result["ok"]:
                result = {"ok": True,
                          "message": "Brilho reaplicado: "
                                     + result["message"]}
        self.log.record("autocorrecao",
                        "%s %s -> %s" % (name, args,
                                         result["message"]))
        return result


def propose_ideas(snap):
    """Ideias de melhoria a partir das metricas. So propostas."""
    ideas = []
    if snap.get("temp_max_c") and snap["temp_max_c"] >= 55:
        ideas.append("Reduzir FPS do espelhamento sob calor "
                     "(ja ha corte termico no LD36; validar limiares)")
    if snap.get("load") and snap["load"] >= 4:
        ideas.append("Investigar processo consumindo CPU e escala "
                     "do Chromium (NURA_CHROMIUM_SCALE)")
    if snap.get("mem_avail_mb") is not None and \
            snap["mem_avail_mb"] < 512:
        ideas.append("Limitar cache/processos do Chromium "
                     "(limites ja aplicados; medir efeito)")
    for svc, state in sorted((snap.get("services") or {}).items()):
        if state not in ("active", "ativo", "desconhecido"):
            ideas.append("Verificar por que %s esta %s" % (svc, state))
    if not ideas:
        ideas.append("Sistema saudavel; proxima frente sugerida: "
                     "validar GPU Adreno/Freedreno para tirar o "
                     "Chromium do software")
    return ideas


# --------------------------------------------------------------------
# o assistente
# --------------------------------------------------------------------

class Assistant(object):
    def __init__(self, cfg=None, provider=None, actions=None,
                 voice=None, shell=None):
        self.cfg = cfg or load_config()
        self.provider = provider or Provider(self.cfg)
        self.log = AdminLog()
        self.monitor = Monitor(log=self.log)
        self.healer = SelfHeal(log=self.log)
        self.actions = actions or Actions(shell=shell,
                                          monitor=self.monitor,
                                          healer=self.healer)
        if getattr(self.actions, "monitor", None) is None:
            self.actions.monitor = self.monitor
            self.actions.healer = self.healer
        self.voice = voice or Voice(self.cfg, self.provider)
        self.history = []
        self.pending = None          # (nome, args) aguardando confirmacao

    @property
    def name(self):
        return self.cfg.get("name") or DEFAULT_NAME

    def greeting(self):
        modo = "online" if self.provider.online else \
            "modo local, sem chave de API"
        return ("Boa noite, Johnny. %s ao seu dispor (%s). "
                "Pergunte por texto ou segure o botao para falar."
                % (self.name, modo))

    def ask(self, text, confirmed=False):
        """Uma rodada de conversa. Retorna dict texto/acao/fonte."""
        text = str(text or "").strip()[:MAX_TEXT]
        if not text:
            return {"texto": "Nao ouvi nada, Johnny.", "fonte": "local"}
        if self.pending and _normalize(text) in (
                "sim", "confirmo", "pode", "vai", "ok"):
            nome, args = self.pending
            self.pending = None
            result = self.actions.execute(nome, args, confirmed=True)
            return {"texto": result["message"], "acao": nome,
                    "fonte": "local"}
        self.pending = None
        if self.provider.online:
            try:
                return self._ask_online(text, confirmed)
            except Exception as exc:
                local = self._ask_offline(text, confirmed)
                local["texto"] = ("A nuvem nao respondeu (%s). "
                                  % exc) + local["texto"]
                return local
        return self._ask_offline(text, confirmed)

    def _ask_online(self, text, confirmed):
        system = PERSONALITY.format(name=self.name)
        system += "\nAcoes permitidas: " + self.actions.describe()
        messages = [{"role": "system", "content": system}]
        messages.extend(self.history[-MAX_HISTORY:])
        messages.append({"role": "user", "content": text})
        reply = self.provider.chat(messages)
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": reply})
        parsed = _parse_action_reply(reply)
        if parsed is None:
            return {"texto": reply.strip(), "fonte": "online"}
        resposta, nome, args = parsed
        try:
            result = self.actions.execute(nome, args,
                                          confirmed=confirmed)
        except ActionError as exc:
            return {"texto": "%s (acao recusada: %s)" % (resposta, exc),
                    "fonte": "online"}
        if result.get("needs_confirmation"):
            self.pending = (nome, args)
            return {"texto": resposta + " Confirma? Diga 'sim'.",
                    "acao": nome, "needs_confirmation": True,
                    "fonte": "online"}
        texto = resposta
        if result["message"] and result["message"] not in texto:
            texto = (texto + " " + result["message"]).strip()
        return {"texto": texto, "acao": nome, "fonte": "online"}

    def _ask_offline(self, text, confirmed):
        """Comandos locais sem IA: honesto sobre o limite."""
        norm = _normalize(text)
        nome = self.name
        if any(k in norm for k in ("status", "temperatura", "cpu",
                                   "bateria", "como voce esta",
                                   "como esta o sistema")):
            result = self.actions.execute("status_sistema")
            return {"texto": "Relatorio rapido, Johnny: "
                             + result["message"], "fonte": "local"}
        if "hora" in norm or "horas" in norm:
            return {"texto": "Sao %s." % time.strftime("%H:%M"),
                    "fonte": "local"}
        m = re.search(r"brilho\D*(\d{1,3})", norm)
        if m:
            result = self.actions.execute(
                "brilho", {"percentual": int(m.group(1))})
            return {"texto": result["message"], "fonte": "local"}
        if "espelhar" in norm or "tv" in norm:
            comando = "stop" if "parar" in norm or "desligar" in norm \
                else "start"
            result = self.actions.execute("espelhar_tv",
                                          {"comando": comando})
            return {"texto": result["message"], "fonte": "local"}
        m = re.search(r"(?:abrir|abre|abra)\s+(.+)", norm)
        if m:
            result = self.actions.execute("abrir_app",
                                          {"nome": m.group(1).strip()})
            return {"texto": result["message"], "fonte": "local"}
        if "monitor" in norm or "desempenho" in norm:
            result = self.actions.execute("monitor")
            return {"texto": result["message"], "fonte": "local"}
        if "ideia" in norm or "melhorar" in norm:
            result = self.actions.execute("ideias")
            return {"texto": result["message"], "fonte": "local"}
        if "ajuda" in norm or "o que voce faz" in norm:
            return {"texto": "No modo local eu sei: status do sistema, "
                             "hora, brilho, monitor de desempenho, ideias, "
                             "espelhar na TV e abrir "
                             "aplicativos. Para conversa completa, "
                             "configure a chave da API em "
                             "~/.config/nura/assistant.json (0600).",
                    "fonte": "local"}
        return {"texto": "Estou em modo local, sem chave de API, "
                         "Johnny — esse pedido eu ainda nao sei "
                         "resolver sozinho. Diga 'ajuda' para ver o "
                         "que ja funciona. (%s)" % nome,
                "fonte": "local"}

    def ask_voice(self, seconds=6):
        wav = self.voice.record(seconds=seconds)
        try:
            heard = self.voice.transcribe(wav)
        finally:
            try:
                os.unlink(wav)
            except OSError:
                pass
        result = self.ask(heard)
        result["ouvi"] = heard
        return result

    def speak(self, text):
        if not self.cfg.get("speak", True):
            return None
        return self.voice.speak(text)


def _parse_action_reply(reply):
    """Extrai {resposta, acao:{nome,args}} do texto do modelo."""
    text = str(reply or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    acao = data.get("acao")
    if not isinstance(acao, dict) or not acao.get("nome"):
        return None
    return (str(data.get("resposta") or "Feito."),
            str(acao["nome"]), acao.get("args") or {})


# --------------------------------------------------------------------
# painel no desktop
# --------------------------------------------------------------------

class AssistantApp(App):
    """Janela do assistente: conversa, botao de falar, estado real."""

    title = "Jarvis"
    icon = "cpu"
    width = 760
    height = 620
    min_width = 480
    min_height = 420
    resizable = True

    def __init__(self, shell=None, assistant=None, **kw):
        try:
            App.__init__(self, shell=shell, **kw)
        except TypeError:      # sem cairo, App degrada para object
            self.shell = shell
            self.window = None
        self.assistant = assistant or Assistant(shell=shell)
        self.title = self.assistant.name
        self.messages = [("assistente", self.assistant.greeting())]
        self.input_text = ""
        self._talk_rect = (0, 0, 0, 0)
        self._send_rect = (0, 0, 0, 0)
        self._input_rect = (0, 0, 0, 0)

    def content_rect(self):
        win = getattr(self, "window", None)
        if win is not None:
            try:
                return win.content_rect()
            except Exception:
                pass
        return (0, 0, self.width, self.height)

    # ---------------------------------------------------------
    # teclado virtual nativo do shell
    # ---------------------------------------------------------

    def _open_keyboard(self):
        """Tocar no campo abre o teclado nativo e registra o Jarvis
        como alvo das teclas (mesmo padrao do NurArm Start/Terminal).
        Sem isso o campo era so desenho: bug confirmado no aparelho
        em 17/12/2026."""
        sh = getattr(self, "shell", None)
        if sh is None:
            return False
        set_focus = getattr(sh, "set_key_focus", None)
        if callable(set_focus):
            set_focus(self)
            return True
        fn = getattr(sh, "open_keyboard", None)
        if callable(fn):
            fn()
            return True
        return False

    def _close_keyboard(self):
        sh = getattr(self, "shell", None)
        if sh is None:
            return
        if getattr(sh, "key_focus", None) is self:
            set_focus = getattr(sh, "set_key_focus", None)
            if callable(set_focus):
                set_focus(None)
                return
        fn = getattr(sh, "close_keyboard", None)
        if callable(fn):
            fn()

    def on_close(self):
        self._close_keyboard()

    def submit(self, text=None):
        text = (self.input_text if text is None else text).strip()
        if not text:
            return None
        self.input_text = ""
        self._close_keyboard()
        self.messages.append(("voce", text))
        result = self.assistant.ask(text)
        self.messages.append(("assistente", result["texto"]))
        self.messages = self.messages[-30:]
        return result

    def push_to_talk(self, seconds=6):
        try:
            result = self.assistant.ask_voice(seconds=seconds)
        except ActionError as exc:
            self.messages.append(("assistente", str(exc)))
            return None
        self.messages.append(("voce", result.get("ouvi", "")))
        self.messages.append(("assistente", result["texto"]))
        try:
            self.assistant.speak(result["texto"])
        except ActionError:
            pass                       # texto ja esta no painel
        return result

    def on_key(self, key):
        """Tecla do teclado nativo (objeto .key/.text do shell, com
        "Return"/"BackSpace") ou string simples (testes/legado)."""
        if not isinstance(key, str):
            key = getattr(key, "key", "") or getattr(key, "text", "")
        if key in ("\r", "\n", "Return", "Enter", "KP_Enter"):
            self.submit()
        elif key in ("\x7f", "\b", "BackSpace"):
            self.input_text = self.input_text[:-1]
        elif key in ("Escape", "Esc"):
            self._close_keyboard()
        elif isinstance(key, str) and len(key) == 1 and key >= " ":
            self.input_text = (self.input_text + key)[:MAX_TEXT]
        return True

    def on_touch(self, ev):
        x, y = getattr(ev, "x", 0), getattr(ev, "y", 0)
        for rect, fn in ((self._input_rect, self._open_keyboard),
                         (self._talk_rect, self.push_to_talk),
                         (self._send_rect, self.submit)):
            rx, ry, rw, rh = rect
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                fn()
                return True
        return False

    def draw(self, p):
        th = p.theme
        x, y, w, h = self.content_rect()
        p.round(x, y, w, h, th.radius, color=th.panel)
        p.text(self.assistant.name, x + th.pad, y + th.pad + 18,
               size=22, weight="bold")
        estado = "online" if self.assistant.provider.online else \
            "modo local (sem chave de API)"
        p.text(estado, x + th.pad, y + th.pad + 44, size=13,
               color=th.dim)
        try:
            monitor = self.assistant.monitor.summary()
        except Exception:
            monitor = ""
        if monitor:
            p.text(monitor[:110], x + th.pad, y + th.pad + 64,
                   size=12, color=th.dim)
        cy = y + th.pad + 92
        for quem, texto in self.messages[-8:]:
            rotulo = "Voce: " if quem == "voce" else \
                self.assistant.name + ": "
            for linha in _wrap(rotulo + texto, 72):
                if cy > y + h - 120:
                    break
                p.text(linha, x + th.pad, cy, size=15)
                cy += 22
            cy += 6
        by = y + h - th.pad - 52
        self._talk_rect = (x + th.pad, by, 220, 52)
        self._send_rect = (x + w - th.pad - 140, by, 140, 52)
        p.round(*self._talk_rect[:2], 220, 52, th.radius,
                color=th.accent)
        p.text("Segurar e falar", x + th.pad + 16, by + 32, size=16)
        self._input_rect = (x + th.pad + 236, by,
                            w - th.pad * 2 - 392, 52)
        p.round(*self._input_rect[:2], self._input_rect[2], 52,
                th.radius, color=th.panel_hi)
        p.text(self.input_text[-40:] or "Digite ou fale...",
               x + th.pad + 252, by + 32, size=15, color=th.dim)
        p.round(*self._send_rect[:2], 140, 52, th.radius,
                color=th.accent)
        p.text("Enviar", x + w - th.pad - 104, by + 32, size=16)


def _wrap(text, width):
    lines, current = [], ""
    for word in str(text).split():
        if len(current) + len(word) + 1 > width and current:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    if current:
        lines.append(current)
    return lines or [""]


# --------------------------------------------------------------------
# CLI: nura-assistant [pergunta...] | --status | --falar | --voz
# --------------------------------------------------------------------

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        cfg = load_config()
    except (ConfigError, ValueError, OSError) as exc:
        print("configuracao invalida: %s" % exc)
        return 2
    assistant = Assistant(cfg=cfg)
    if argv and argv[0] == "--status":
        print("%s: %s, modelo %s, provedor %s"
              % (assistant.name,
                 "online" if assistant.provider.online
                 else "modo local (sem chave)",
                 cfg["model"], cfg["base_url"]))
        print("acoes:", assistant.actions.describe())
        return 0
    if argv and argv[0] == "--voz-diagnostico":
        print(assistant.voice.diagnose_text())
        return 0
    if argv and argv[0] in ("--monitor", "--ideias"):
        result = assistant.actions.execute(
            "monitor" if argv[0] == "--monitor" else "ideias")
        print(result["message"])
        return 0
    falar = "--falar" in argv
    argv = [a for a in argv if a != "--falar"]
    try:
        if argv and argv[0] == "--voz":
            result = assistant.ask_voice()
            print("voce:", result.get("ouvi", ""))
        elif argv:
            result = assistant.ask(" ".join(argv))
        else:
            print(assistant.greeting())
            return 0
    except ActionError as exc:
        print(str(exc))
        return 1
    print("%s: %s" % (assistant.name, result["texto"]))
    if falar:
        try:
            assistant.speak(result["texto"])
        except ActionError as exc:
            print("(sem voz: %s)" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())

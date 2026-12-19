"""Read-only session status and a narrowly scoped privileged request."""
import os
import socket
import subprocess
import time

HELPER = "/usr/bin/nura-charge-control"
STATE = "/run/nura-wall/state"
SOCKET = os.environ.get("NURA_POWER_SOCKET", "/run/nura/power.sock")

# Estados que o daemon de carga publica. Qualquer outro valor -- ou
# arquivo ausente/ilegivel -- e desconhecido e o padrao seguro e
# nunca oferecer "tomada" (A12): num caminho que comanda hardware,
# so se liga a partir de estado conhecido.
KNOWN_STATES = ("ativo", "iniciando", "interrompido",
                "restauracao_pendente", "tempo_encerrado", "desligado")
# Estados conhecidos a partir dos quais ligar de novo faz sentido.
STARTABLE_STATES = ("desligado", "tempo_encerrado", "interrompido")
# Idade maxima do arquivo de estado para ele valer como leitura
# atual. O broker republica a cada segundo enquanto ativo; parado,
# o arquivo envelhece -- e estado velho nunca aparece como atual
# (CANDW: power_supply vazio e estado velho na tela).
STATE_MAX_AGE_S = 15


def _live_state(socket_path):
    """Estado ao vivo do broker (status), ou None sem resposta valida.

    Fonte real quando o broker responde; so aceita o formato exato
    "ok state=<conhecido>" -- outro servidor no mesmo socket (o
    wall_runner da imagem fala outro protocolo) e ignorado.
    """
    if not socket_path:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            sock.connect(socket_path)
            sock.sendall(b"status\n")
            reply = sock.recv(128).decode("ascii", "replace").strip()
    except OSError:
        return None
    if reply.startswith("ok state="):
        state = reply[len("ok state="):].strip()
        if state in KNOWN_STATES:
            return state
    return None


def session(helper=HELPER, path=STATE, now=None, socket_path=SOCKET):
    available = os.path.isfile(helper) and os.access(helper, os.X_OK)
    if not available:
        return None
    live = _live_state(socket_path)
    if live is not None:
        state, fresh = live, True
    else:
        try:
            with open(path, encoding="ascii") as stream:
                data = dict(line.strip().split("=", 1)
                            for line in stream if "=" in line)
        except (OSError, ValueError, UnicodeError):
            data = {}
        state = data.get("state")
        if state not in KNOWN_STATES:
            state = None
        if now is None:
            now = time.clock_gettime(
                getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
        try:
            age = now - float(data.get("updated", "nan"))
            fresh = 0 <= age <= STATE_MAX_AGE_S
        except ValueError:
            fresh = False
    uncertain = state in ("ativo", "iniciando") and not fresh
    active = state in ("ativo", "iniciando") and fresh
    value = {"ativo": "700 mA | ate 2 h", "iniciando": "Ativando | ate 2 h",
             "interrompido": "Interrompido: cabo ou temperatura",
             "restauracao_pendente": "Falha ao restaurar: use recovery",
             "tempo_encerrado": "Sessao encerrada",
             "desligado": "Desligado | ate 2 h"}.get(
                 state, "Sem leitura de carga")
    if uncertain:
        value = "Estado incerto: desligue e verifique"
    elif state is not None and not fresh:
        # Conhecido mas velho: rotula sem leitura em vez de mostrar
        # o estado antigo como se fosse o atual. O pedido continua
        # possivel a partir de estado ligavel conhecido porque quem
        # comanda revalida no broker/helper (A12) antes do hardware.
        value = "Sem leitura (ultimo estado: %s)" % state
    return {"active": active, "value": value, "fresh": fresh,
            "request": "tomada" if state in STARTABLE_STATES else "desligar"}


def request(action):
    if action not in ("tomada", "desligar"):
        return "Acao de carga invalida"
    try:
        result = subprocess.run(["/usr/bin/sudo", "-n", HELPER, action],
                                capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "Falha ao solicitar carga: %s" % exc
    if result.returncode:
        return "Falha ao solicitar carga: %s" % (result.stderr.strip() or result.returncode)
    return None

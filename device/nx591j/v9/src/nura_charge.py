"""Read-only session status and a narrowly scoped privileged request."""
import os
import subprocess
import time

HELPER = "/usr/bin/nura-charge-control"
STATE = "/run/nura-wall/state"

# Estados que o daemon de carga publica. Qualquer outro valor -- ou
# arquivo ausente/ilegivel -- e desconhecido e o padrao seguro e
# nunca oferecer "tomada" (A12): num caminho que comanda hardware,
# so se liga a partir de estado conhecido.
KNOWN_STATES = ("ativo", "iniciando", "interrompido",
                "restauracao_pendente", "tempo_encerrado", "desligado")
# Estados conhecidos a partir dos quais ligar de novo faz sentido.
STARTABLE_STATES = ("desligado", "tempo_encerrado", "interrompido")


def session(helper=HELPER, path=STATE, now=None):
    available = os.path.isfile(helper) and os.access(helper, os.X_OK)
    if not available:
        return None
    try:
        with open(path, encoding="ascii") as stream:
            data = dict(line.strip().split("=", 1) for line in stream if "=" in line)
    except (OSError, ValueError, UnicodeError):
        data = {}
    state = data.get("state")
    if state not in KNOWN_STATES:
        state = None
    if now is None:
        now = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    try:
        age = now - float(data.get("updated", "nan"))
        fresh = 0 <= age <= 15
    except ValueError:
        fresh = False
    uncertain = state in ("ativo", "iniciando") and not fresh
    active = state in ("ativo", "iniciando") and fresh
    value = {"ativo": "700 mA | ate 2 h", "iniciando": "Ativando | ate 2 h",
             "interrompido": "Interrompido: cabo ou temperatura",
             "restauracao_pendente": "Falha ao restaurar: use recovery",
             "tempo_encerrado": "Sessao encerrada", "desligado": "Desligado | ate 2 h"}.get(
                 state, "Estado desconhecido")
    if uncertain:
        value = "Estado incerto: desligue e verifique"
    return {"active": active, "value": value,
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

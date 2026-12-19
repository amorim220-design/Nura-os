#!/usr/bin/env python3
"""Cliente do servico nura-game-mode (Modo jogo, PR #43).

Unico lugar que conhece o protocolo do socket: Control Center e
Game Hub importam daqui, para o parse nunca divergir entre os dois.

O servico (root so pelo scaling_governor) escuta em
/run/nura/game-mode/toggle; o desktop (dev) so manda
status/start/stop. O servico tem trava termica propria (recusa
ligar >=55 C, desliga e restaura >=60 C, bateria <30% sem
carregador recusa) e reporta a GPU de verdade (DT + render
node; render node do display sozinho nao conta) --
sem servico, o estado e "offline" com motivo; sem GPU, quem
mostra diz que e so CPU. Nada inventado, nada de sudo.
"""

GAME_MODE_SOCKET = "/run/nura/game-mode/toggle"
GAME_MODE_STATES = ("idle", "live", "blocked", "error", "offline")
GAME_MODE_BLOCKED = {
    "superaquecido": "quente demais; espere esfriar (trava 55/60 C)",
    "bateria-baixa": "bateria abaixo de 30% sem carregador",
    "sem-governor-performance": "governor performance indisponivel",
}

__all__ = ["GAME_MODE_SOCKET", "GAME_MODE_STATES", "GAME_MODE_BLOCKED",
           "game_mode_request", "probe_game_mode",
           "game_mode_reason_text"]


def game_mode_reason_text(reason):
    """Motivo de bloqueio em linguagem do dono (nunca o codigo cru)."""
    return GAME_MODE_BLOCKED.get(reason, reason or "bloqueado")


def game_mode_request(cmd="status", path=GAME_MODE_SOCKET):
    """Uma palavra fixa; devolve (estado, motivo, gpu, temp)."""
    import socket as _socket
    try:
        with _socket.socket(_socket.AF_UNIX) as s:
            s.settimeout(0.3)
            s.connect(path)
            s.sendall(cmd.encode("ascii"))
            parts = s.recv(96).decode("ascii").strip().split()
    except (OSError, UnicodeError):
        return "offline", "", False, None
    if not parts or parts[0] not in GAME_MODE_STATES:
        return "offline", "", False, None
    reason, gpu, temp = "", False, None
    for part in parts[1:]:
        if part == "gpu=on":
            gpu = True
        elif part == "gpu=off":
            gpu = False
        elif part.startswith("temp=") and part[5:] != "-":
            try:
                temp = float(part[5:])
            except ValueError:
                temp = None
        elif not reason:
            reason = part
    return parts[0], reason, gpu, temp


def probe_game_mode(path=GAME_MODE_SOCKET, request=None):
    """Estado do modo jogo pronto para a tela (honesto sem servico)."""
    request = request or game_mode_request
    state, reason, gpu, temp = request("status", path)
    if state == "offline":
        return {"available": False, "state": state, "gpu": False,
                "temp": None, "value": "servico indisponivel",
                "on": False,
                "reason": "servico nura-game-mode nao responde em "
                          + path}
    temp_txt = (" - %.0f C" % temp) if temp is not None else ""
    if state == "live":
        value = "ligado - CPU performance%s%s" % (
            " + GPU" if gpu else " (sem GPU)", temp_txt)
        why = ""
    elif state == "blocked":
        value = "bloqueado" + temp_txt
        why = game_mode_reason_text(reason)
    elif state == "error":
        # motivo do servico na tela (ex.: cpufreq ausente), nao so
        # "veja o log": sem journal no boot, o motivo se perdia.
        value = "erro no governor"
        why = (game_mode_reason_text(reason) if reason
               else "escrita recusada sem detalhe do servico")
    else:
        value = "desligado%s%s" % (
            " - GPU presente" if gpu else " - sem GPU", temp_txt)
        why = ""
    return {"available": True, "state": state, "gpu": gpu,
            "temp": temp, "value": value, "on": state == "live",
            "reason": why}

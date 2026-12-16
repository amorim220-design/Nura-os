"""LD36 Control Center extension and optional temporary X11 button."""
import os
import socket
import sys

LABELS = {
    'idle': ('Som do Chromium', 'Iniciar'),
    'starting': ('Conectando à TV', 'Parar'),
    'live': ('Som ativo', 'Parar'),
    'stopping': ('Encerrando', ''),
    'blocked': ('Inicie a TV', ''),
    'error': ('Verificar áudio', 'Tentar'),
    'offline': ('Som indisponível', ''),
}


def request(cmd='status', path=None):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(0.15)
            s.connect(sys.argv[1] if path is None else path)
            s.sendall(cmd.encode('ascii'))
            value = s.recv(32).decode('ascii')
            return value if value in LABELS else 'offline'
    except (OSError, UnicodeError):
        return 'offline'


def action_for(state):
    if state in ('starting', 'live'):
        return 'stop'
    if state in ('idle', 'error'):
        return 'start'
    return 'status'



def floating(path=None, display=':0'):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from x11_button import floating_button
    floating_button(
        labels=LABELS, get_state=lambda: request(path=path),
        action_for=action_for, on_action=lambda cmd: request(cmd, path),
        title_for=lambda state, title: ('Parar · ' + title)
        if state in ('live', 'starting') else title,
        subtitle_for=lambda state: 'Todas as abas  •  TV'
        if state != 'error' else 'Toque para tentar novamente',
        x=1615, y=188, display=display)


if __name__ == '__main__':
    floating()

"""LD36 Control Center extension and optional temporary X11 button."""
import os
import socket
import sys

LABELS = {
    'idle': ('Transmitir para TV', 'Iniciar'),
    'starting': ('Conectando à TV', 'Parar'),
    'live': ('TV ativa · 720p', 'Parar'),
    'stopping': ('Encerrando', ''),
    'blocked': ('Verificar USB', ''),
    'error': ('Verificar LD36', 'Tentar'),
    'offline': ('TV indisponível', ''),
}


DEFAULT_SOCKET = '/run/nura/ld36-live.sock'


def request(cmd='status', path=DEFAULT_SOCKET):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(0.15)
            s.connect(path)
            s.sendall(cmd.encode('ascii'))
            parts = s.recv(256).decode('ascii', 'replace').split()
            value = parts[0] if parts else ''
            return value if value in LABELS else 'offline'
    except (OSError, UnicodeError):
        return 'offline'


def action_for(state):
    if state in ('starting', 'live'):
        return 'stop'
    if state in ('idle', 'error'):
        return 'start'
    return 'status'


def install(module):
    if getattr(module, '_tv_added', False):
        return
    original, draw = module.build_controls, module.ControlDeck._draw_button

    def controls(*args, **kwargs):
        cards = original(*args, **kwargs)
        state = request()
        title, label = LABELS[state]
        def act():
            result = request(action_for(state))
            if result in ('error', 'blocked', 'offline'):
                return LABELS[result][0]
        cards.append(module.Control(name='Transmitir para TV', icon='info',
                     value='LD36 · tela inteira' if state == 'idle' else title,
                     available=bool(label), action=act if label else None,
                     kind='button', detail='Compartilha a tela inteira',
                     extra={'ld36': label}))
        return cards

    def button(self, p, ctrl, rect):
        if 'ld36' not in ctrl.extra:
            return draw(self, p, ctrl, rect)
        p.button(*rect, ctrl.extra['ld36'], pressed=bool(self.pressed and
                 self.pressed[1] is ctrl), size=self.theme.font_small)

    module.build_controls = controls
    module.ControlDeck._draw_button = button
    module._tv_added = True



def floating(path=DEFAULT_SOCKET, display=':0'):
    # Lazy sibling import: install()/request() stay usable when this
    # module is loaded by the desktop without its directory on sys.path.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from x11_button import floating_button
    floating_button(
        labels=LABELS, get_state=lambda: request(path=path),
        action_for=action_for, on_action=lambda cmd: request(cmd, path),
        title_for=lambda state, title: ('Parar · ' + title)
        if state in ('live', 'starting') else title,
        subtitle_for=lambda state: 'LD36  •  Tela inteira'
        if state != 'error' else 'Toque para tentar novamente',
        x=1615, y=96, display=display)


if __name__ == '__main__':
    floating()

"""LD36 Control Center extension and optional temporary X11 button."""
import socket

LABELS = {
    'idle': ('Transmitir para TV', 'Iniciar'),
    'starting': ('Conectando à TV', 'Parar'),
    'live': ('TV ativa · 720p', 'Parar'),
    'stopping': ('Encerrando', ''),
    'blocked': ('Verificar USB', ''),
    'error': ('Verificar LD36', 'Tentar'),
    'offline': ('TV indisponível', ''),
}


def request(cmd='status'):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(0.15)
            s.connect('/run/nura/ld36-live.sock')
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


def floating():
    import ctypes as c
    import time
    from select import select
    P, I, U, D = c.c_void_p, c.c_int, c.c_ulong, c.c_double
    x, ca = c.CDLL('libX11.so.6'), c.CDLL('libcairo.so.2')
    def call(lib, key, result, types, *args):
        f = getattr(lib, key)
        f.argtypes, f.restype = types, result
        return f(*args)
    def X(key, result, types, *args):
        return call(x, 'X'+key, result, types, *args)
    display = X('OpenDisplay', P, [c.c_char_p], b':0')
    if not display:
        raise RuntimeError('display')
    root = X('DefaultRootWindow', U, [P], display)
    visual = X('DefaultVisual', P, [P,I], display, 0)
    w,h = 282,82
    win = X('CreateSimpleWindow', U, [P,U,I,I,I,I,I,U,U], display,root,1615,96,w,h,0,0,0x102638)
    class Attr(c.Structure):
        _fields_ = [('pix',U),('bg',U),('bpix',U),('border',U),('bit',I),('win',I),
                    ('back',I),('planes',U),('pixel',U),('save',I),('events',U),
                    ('noevents',U),('override',I),('colormap',U),('cursor',U)]
    attr = Attr(override=1)
    X('ChangeWindowAttributes', I,[P,U,U,P],display,win,1<<9,c.byref(attr))
    X('SelectInput',I,[P,U,U],display,win,(1<<15)|(1<<2)|(1<<3))
    X('MapRaised',I,[P,U],display,win)
    surf = call(ca,'cairo_xlib_surface_create',P,[P,U,P,I,I],display,win,visual,w,h)
    cr = call(ca,'cairo_create',P,[P],surf)
    def draw(key, types=(), *args):
        call(ca,'cairo_'+key,None,[P,*types],cr,*args)
    def paint(state):
        active = state in ('live','starting')
        draw('set_source_rgb',[D,D,D],.05,.12,.19)
        draw('paint')
        draw('set_source_rgb',[D,D,D],*((1,.42,.3) if active else (.1,.87,1)))
        draw('rectangle',[D]*4,0,0,6,h)
        draw('fill')
        draw('select_font_face',[c.c_char_p,I,I],b'sans',0,1)
        title, label = LABELS[state]
        for y, size, text in ((33,22,('Parar · '+title) if active else title),
                              (62,16,'LD36  •  Tela inteira' if state != 'error' else 'Toque para tentar novamente')):
            draw('set_font_size',[D],size)
            draw('move_to',[D,D],17,y)
            draw('show_text',[c.c_char_p],text.encode())
            draw('set_source_rgb',[D,D,D],.84,.91,.98)
        call(ca,'cairo_surface_flush',None,[P],surf)
        X('Flush',I,[P],display)
    class Button(c.Structure):
        _fields_ = [('kind',I),('serial',U),('sent',I),('d',P),('win',U),
                    ('root',U),('sub',U),('time',U),('x',I),('y',I),('xr',I),
                    ('yr',I),('mask',I),('button',I)]
    fd = X('ConnectionNumber',I,[P],display)
    ev = (U*24)()
    last, pressed, allow = None, None, 0
    while True:
        state = request()
        if state != last:
            paint(state)
            last = state
        while X('Pending',I,[P],display):
            X('NextEvent',I,[P,P],display,c.byref(ev))
            e = Button.from_buffer(ev)
            if e.kind == 12:
                paint(state)
            if e.kind in (4,5) and e.button == 1 and not e.sent:
                if e.kind == 4:
                    pressed = action_for(state)
                elif pressed:
                    if (0 <= e.x < w and 0 <= e.y < h and time.monotonic() >= allow
                            and pressed == action_for(state)):
                        request(pressed)
                        allow = time.monotonic()+0.8
                    pressed = None
        select([fd],[],[],0.45)


if __name__ == '__main__':
    floating()

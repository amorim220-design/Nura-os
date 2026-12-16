"""Shared floating X11 button for the LD36 controls (B8).

tv_control, chromium_audio_button and tv_combined each carried a
near-identical copy of this window/paint/event loop, differing only
in labels, geometry, subtitle and how state/actions are fetched.
Those differences are explicit parameters here; the copies are gone.

Expose bursts are coalesced (B9): all pending events are drained
(bounded per iteration), button presses are handled in order, and
the window is repainted at most once per iteration however many
Expose events arrived.
"""
import time
from select import select

EXPOSE = 12
BUTTON_PRESS = 4
BUTTON_RELEASE = 5
MAX_EVENTS_PER_TICK = 256


def coalesce_events(events):
    """Split drained (kind, payload) events into (expose, others).

    Pure helper so the coalescing policy is testable without X11:
    any number of Expose events collapse to one repaint request,
    every other event keeps its order.
    """
    expose = False
    others = []
    for kind, payload in events:
        if kind == EXPOSE:
            expose = True
        else:
            others.append((kind, payload))
    return expose, others


def floating_button(*, labels, get_state, action_for, on_action,
                    title_for, subtitle_for, x=1615, y=96, width=282,
                    height=82, display=':0', active_states=('live', 'starting'),
                    poll_interval=0.45):
    """Run the floating button until killed.

    labels: state -> (title, button label); get_state() -> state;
    action_for(state) -> command; on_action(command) performs it;
    title_for(state, title) and subtitle_for(state) -> painted text.
    display is a local X display name (':0' by default, B8).
    """
    if not (isinstance(display, str) and display.startswith(':')
            and display[1:].replace('.', '', 1).isdigit()):
        raise ValueError('display must be a local display like :0')
    import ctypes as c
    P, I, U, D = c.c_void_p, c.c_int, c.c_ulong, c.c_double
    xlib, ca = c.CDLL('libX11.so.6'), c.CDLL('libcairo.so.2')

    def call(lib, key, result, types, *args):
        f = getattr(lib, key)
        f.argtypes, f.restype = types, result
        return f(*args)

    def X(key, result, types, *args):
        return call(xlib, 'X' + key, result, types, *args)

    disp = X('OpenDisplay', P, [c.c_char_p], display.encode())
    if not disp:
        raise RuntimeError('display')
    root = X('DefaultRootWindow', U, [P], disp)
    visual = X('DefaultVisual', P, [P, I], disp, 0)
    w, h = width, height
    win = X('CreateSimpleWindow', U, [P, U, I, I, I, I, I, U, U],
            disp, root, x, y, w, h, 0, 0, 0x102638)

    class Attr(c.Structure):
        _fields_ = [('pix', U), ('bg', U), ('bpix', U), ('border', U), ('bit', I), ('win', I),
                    ('back', I), ('planes', U), ('pixel', U), ('save', I), ('events', U),
                    ('noevents', U), ('override', I), ('colormap', U), ('cursor', U)]

    attr = Attr(override=1)
    X('ChangeWindowAttributes', I, [P, U, U, P], disp, win, 1 << 9, c.byref(attr))
    X('SelectInput', I, [P, U, U], disp, win, (1 << 15) | (1 << 2) | (1 << 3))
    X('MapRaised', I, [P, U], disp, win)
    surf = call(ca, 'cairo_xlib_surface_create', P, [P, U, P, I, I], disp, win, visual, w, h)
    cr = call(ca, 'cairo_create', P, [P], surf)

    def draw(key, types=(), *args):
        call(ca, 'cairo_' + key, None, [P, *types], cr, *args)

    def paint(state):
        active = state in active_states
        draw('set_source_rgb', [D, D, D], .05, .12, .19)
        draw('paint')
        draw('set_source_rgb', [D, D, D], *((1, .42, .3) if active else (.1, .87, 1)))
        draw('rectangle', [D] * 4, 0, 0, 6, h)
        draw('fill')
        draw('select_font_face', [c.c_char_p, I, I], b'sans', 0, 1)
        title, _label = labels[state]
        for ty, size, text in ((33, 22, title_for(state, title)),
                               (62, 16, subtitle_for(state))):
            draw('set_font_size', [D], size)
            draw('move_to', [D, D], 17, ty)
            draw('show_text', [c.c_char_p], text.encode())
            draw('set_source_rgb', [D, D, D], .84, .91, .98)
        call(ca, 'cairo_surface_flush', None, [P], surf)
        X('Flush', I, [P], disp)

    class Button(c.Structure):
        _fields_ = [('kind', I), ('serial', U), ('sent', I), ('d', P), ('win', U),
                    ('root', U), ('sub', U), ('time', U), ('x', I), ('y', I), ('xr', I),
                    ('yr', I), ('mask', I), ('button', I)]

    fd = X('ConnectionNumber', I, [P], disp)
    ev = (U * 24)()
    last, pressed, allow = None, None, 0
    while True:
        state = get_state()
        # Drain first, paint once: an Expose burst (or a state change
        # plus Exposes) costs one repaint, not one per event (B9).
        drained = []
        while X('Pending', I, [P], disp) and len(drained) < MAX_EVENTS_PER_TICK:
            X('NextEvent', I, [P, P], disp, c.byref(ev))
            e = Button.from_buffer(ev)
            drained.append((e.kind, (e.button, e.sent, e.x, e.y)))
        expose, others = coalesce_events(drained)
        for kind, (button, sent, ex, ey) in others:
            if kind in (BUTTON_PRESS, BUTTON_RELEASE) and button == 1 and not sent:
                if kind == BUTTON_PRESS:
                    pressed = action_for(state)
                elif pressed:
                    if (0 <= ex < w and 0 <= ey < h
                            and time.monotonic() >= allow
                            and pressed == action_for(state)):
                        on_action(pressed)
                        allow = time.monotonic() + 0.8
                    pressed = None
        if expose or state != last:
            paint(state)
            last = state
        select([fd], [], [], poll_interval)

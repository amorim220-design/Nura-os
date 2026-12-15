"""NX591J X11 soft blank. No suspend or screen locking. No input data saved."""
import ctypes as C
import os
import pwd
import select
import signal
import struct
import subprocess
import time
from pathlib import Path

LIGHT = Path('/sys/class/backlight/backlight/brightness')
BLANK = Path('/sys/class/graphics/fb0/blank')
EVENT = struct.Struct('@llHHi')
IDLE = 600


def open_inputs():
    inputs = {}
    names = {'pm8941_pwrkey': 'power', 'Synaptics S3330': 'touch',
             'pm8941_resin': 'volume', 'gpio-keys': 'volume'}
    for node in Path('/sys/class/input').glob('event*'):
        kind = names.get((node/'device/name').read_text().strip())
        if kind:
            fd = os.open('/dev/input/'+node.name, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            inputs[fd] = kind
    if not {'power', 'touch'} <= set(inputs.values()):
        raise RuntimeError('Missing input device')
    return inputs


def drop_privileges():
    user = pwd.getpwnam('dev')
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.environ.clear()
    os.environ.update(DISPLAY=':0', HOME=user.pw_dir, PATH='/usr/bin:/usr/sbin:/bin:/sbin')


def xset(*args):
    subprocess.run(['/usr/sbin/xset', *args], timeout=3, check=True)


class Cover:
    def __init__(self):
        lib = C.CDLL('libX11.so.6')
        P, W, I = C.c_void_p, C.c_ulong, C.c_int

        def fn(name, result, *args):
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args
            return f

        self.d = fn('XOpenDisplay', P, C.c_char_p)(None)
        if not self.d:
            raise RuntimeError('No display')
        root = fn('XDefaultRootWindow', W, P)(self.d)
        self.w = fn('XCreateSimpleWindow', W, P, W, I, I, C.c_uint, C.c_uint,
                    C.c_uint, W, W)(self.d, root, 0, 0, 1920, 1920, 0, 0, 0)
        self.show = fn('XMapRaised', I, P, W)
        self.hide = fn('XUnmapWindow', I, P, W)
        self.sync = fn('XSync', I, P, I)
        self.grab = fn('XGrabPointer', I, P, W, I, C.c_uint, I, I, W, W, W)
        self.release = fn('XUngrabPointer', I, P, W)

    def enable(self):
        self.show(self.d, self.w)
        self.sync(self.d, 1)
        if self.grab(self.d, self.w, 0, 0, 1, 1, 0, 0, 0):
            self.disable()
            return False
        return True

    def disable(self):
        self.release(self.d, 0)
        self.hide(self.d, self.w)
        self.sync(self.d, 1)


def run():
    inputs = open_inputs()
    drop_privileges()
    cover = Cover()
    xset('s', 'off')
    xset('-dpms')
    requests = []
    for sig, action in [(signal.SIGUSR1, 'sleep'), (signal.SIGUSR2, 'wake'),
                        (signal.SIGTERM, 'stop')]:
        signal.signal(sig, lambda s, f, a=action: requests.append(a))
    dark = False
    saved = 2048
    last = time.monotonic()
    down = None
    release_at = None
    touching = False
    print('ready', flush=True)
    try:
        while True:
            ready = select.select(inputs, [], [], 0.25)[0]
            now = time.monotonic()
            action = requests.pop(0) if requests else None
            if action == 'stop':
                return
            for fd in ready:
                buf = os.read(fd, EVENT.size * 64)
                if not buf:
                    raise RuntimeError('Input disconnected')
                for _, _, kind, code, value in EVENT.iter_unpack(buf):
                    device = inputs[fd]
                    if device == 'touch' and kind in (1, 3):
                        last = now
                        if kind == 1 and code == 330:
                            touching = bool(value)
                        if dark and ((kind == 1 and code == 330 and value == 1) or
                                     (kind == 3 and code == 57 and value >= 0)):
                            action = 'wake'
                        if release_at is not None:
                            release_at = now + 0.25
                    elif device == 'power' and kind == 1 and code == 116:
                        last = now
                        if value == 1:
                            down = now
                        elif value == 0 and down is not None:
                            if now - down < 1.2:
                                action = 'wake' if dark else 'sleep'
                            down = None
                    elif device == 'volume' and kind == 1 and code in (114, 115) and value == 1:
                        last = now
                        if dark:
                            action = 'wake'
            if release_at is not None and now >= release_at and (not touching or now > release_at + 8):
                cover.disable()
                release_at = None
            if action == 'wake':
                if BLANK.read_text().strip() != '0':
                    xset('+dpms')
                    xset('dpms', 'force', 'on')
                    xset('-dpms')
                if dark:
                    LIGHT.write_text(str(saved))
                    dark = False
                    release_at = now + 0.35
                    print('awake', flush=True)
                last = now
            elif not dark and release_at is None and (action == 'sleep' or now-last >= IDLE):
                last = now
                saved = int(LIGHT.read_text())
                if saved < 2:
                    saved = 2048
                if cover.enable():
                    dark = True
                    LIGHT.write_text('1')
                    print('dim', flush=True)
    finally:
        if dark:
            LIGHT.write_text(str(saved))
        cover.disable()


if __name__ == '__main__':
    run()

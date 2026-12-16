"""NX591J X11 soft blank. No suspend or screen locking. No input data saved.

Defesa em profundidade (bug 16/12/2026: tela apagou e nao acordou):
- nenhuma excecao do laco mata o processo com a tela escura: erros de
  brilho/DPMS/input sao logados e retentados, nunca propagados;
- brilho: escrita direta, com fallback para o helper sudo
  /usr/bin/nura-brightness (o mesmo do centro de controle); nunca
  restaura 0 e nunca acima do max_brightness;
- qualquer evento de qualquer dispositivo de entrada acorda;
- dispositivos que somem sao removidos e reabertos periodicamente;
- drop de privilegios mantem os grupos suplementares (input/video),
  sem os quais /dev/input e o backlight ficam inacessiveis.
"""
import ctypes as C
import os
import pwd
import select
import shutil
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

LIGHT = Path('/sys/class/backlight/backlight/brightness')
MAX_LIGHT = Path('/sys/class/backlight/backlight/max_brightness')
BLANK = Path('/sys/class/graphics/fb0/blank')
HELPER = '/usr/bin/nura-brightness'
EVENT = struct.Struct('@llHHi')
IDLE = 600
DEFAULT_BRIGHTNESS = 2048
REOPEN_EVERY = 5.0
HEARTBEAT = Path(os.environ.get('NURA_WAKE_HEARTBEAT', '/tmp/nura-wake.heartbeat'))


def log(msg):
    print('nura-wake: %s' % msg, file=sys.stderr, flush=True)


def clamp_brightness(value, maximum=None):
    """Brilho restaurado nunca e 0 nem acima do maximo do painel."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = DEFAULT_BRIGHTNESS
    if value < 2:
        value = DEFAULT_BRIGHTNESS
    if maximum:
        value = min(value, int(maximum))
    return max(1, value)


def read_maximum(path=MAX_LIGHT):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def set_brightness(value, light=LIGHT, maximum=None, runner=None):
    """Escreve o brilho; fallback helper sudo. Retorna True/False, nao levanta."""
    runner = runner or subprocess.run
    value = clamp_brightness(value, maximum if maximum is not None
                             else read_maximum(Path(light).parent / 'max_brightness'))
    try:
        Path(light).write_text(str(value))
        return True
    except OSError as exc:
        log('escrita direta de brilho falhou (%s); tentando helper' % exc)
    device = Path(light).parent.name
    for cmd in (['/usr/bin/sudo', '-n', HELPER, device, str(value)],
                ['sudo', '-n', HELPER, device, str(value)]):
        try:
            rc = runner(cmd, timeout=3).returncode
        except (OSError, subprocess.SubprocessError) as exc:
            log('helper de brilho indisponivel: %s' % exc)
            continue
        if rc == 0:
            return True
        log('helper de brilho retornou %s' % rc)
    return False


def get_brightness(light=LIGHT):
    try:
        return int(Path(light).read_text().strip())
    except (OSError, ValueError):
        return None


NAMES = {'pm8941_pwrkey': 'power', 'Synaptics S3330': 'touch',
         'pm8941_resin': 'volume', 'gpio-keys': 'volume'}


def open_inputs(base='/sys/class/input', dev='/dev/input', known=None):
    """Abre todos os event* legiveis; conhecidos classificados, resto 'any'.

    Nao exige power+touch: um nome diferente do esperado nao pode
    deixar o aparelho sem blank/wake (era RuntimeError fatal).
    """
    inputs = dict(known or {})
    try:
        nodes = sorted(Path(base).glob('event*'))
    except OSError:
        nodes = []
    for node in nodes:
        path = os.path.join(dev, node.name)
        if any(p == path for p in getattr(open_inputs, '_paths', {}).values()):
            continue
        try:
            name = (node / 'device/name').read_text().strip()
        except OSError:
            name = ''
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as exc:
            log('sem acesso a %s (%s): %s' % (path, name or '?', exc))
            continue
        inputs[fd] = NAMES.get(name, 'any')
        open_inputs._paths[fd] = path
    if not inputs:
        log('nenhum dispositivo de entrada aberto; retentando periodicamente')
    return inputs


open_inputs._paths = {}


def drop_privileges():
    if os.getuid() != 0:
        return
    user = pwd.getpwnam('dev')
    try:
        os.initgroups('dev', user.pw_gid)  # mantem input/video/audio
    except OSError as exc:
        log('initgroups falhou: %s' % exc)
        os.setgroups([user.pw_gid])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.environ.clear()
    os.environ.update(DISPLAY=':0', HOME=user.pw_dir,
                      PATH='/usr/bin:/usr/sbin:/bin:/sbin')


def xset(*args, runner=None):
    """DPMS via xset onde ele estiver; falha vira log, nunca excecao."""
    runner = runner or subprocess.run
    exe = shutil.which('xset') or '/usr/bin/xset'
    try:
        return runner([exe, *args], timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log('xset %s falhou: %s' % (' '.join(args), exc))
        return False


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


class WakeController:
    """Maquina de estados blank/wake, testavel sem hardware."""

    def __init__(self, cover, brightness_set, brightness_get, dpms_on,
                 idle=IDLE, maximum=None):
        self.cover = cover
        self.set_b = brightness_set
        self.get_b = brightness_get
        self.dpms_on = dpms_on
        self.idle = idle
        self.maximum = maximum
        self.dark = False
        self.saved = DEFAULT_BRIGHTNESS
        self.last = 0.0
        self.down = None
        self.touching = False
        self.release_at = None
        self.restore_pending = False

    def sleep(self, now):
        if self.dark:
            return True
        current = self.get_b()
        self.saved = clamp_brightness(current, self.maximum)
        try:
            covered = self.cover.enable()
        except Exception as exc:  # capa X nao pode travar o blank
            log('cover.enable falhou: %s' % exc)
            covered = False
        if not covered:
            log('sem capa preta; nao escurecendo (tela continua utilizavel)')
            self.last = now
            return False
        self.dark = True
        if not self.set_b(1):
            log('nao consegui reduzir o brilho; capa preta mantida')
        self.last = now
        print('dim', flush=True)
        return True

    def wake(self, now):
        self.last = now
        try:
            self.dpms_on()
        except Exception as exc:
            log('dpms_on falhou: %s' % exc)
        if not self.dark and not self.restore_pending:
            return True
        target = clamp_brightness(self.saved, self.maximum)
        if self.set_b(target):
            self.dark = False
            self.restore_pending = False
            self.release_at = now + 0.35
            print('awake', flush=True)
            return True
        # Nao desiste: continua escuro mas retenta a cada tick/evento,
        # com a capa removida para qualquer luz que volte ser visivel.
        self.restore_pending = True
        self._release_cover()
        log('restaurar brilho falhou; retentando')
        return False

    def _release_cover(self):
        try:
            self.cover.disable()
        except Exception as exc:
            log('cover.disable falhou: %s' % exc)

    def handle_event(self, device, kind, code, value, now):
        """Retorna 'wake'/'sleep'/None. Qualquer entrada acorda."""
        if kind == 0:  # EV_SYN: nao e atividade
            return None
        if device == 'power' and kind == 1 and code == 116:
            self.last = now
            if value == 1:
                self.down = now
                return 'wake' if self.dark else None
            if value == 0 and self.down is not None:
                short = now - self.down < 1.2
                self.down = None
                if short:
                    return 'wake' if self.dark else 'sleep'
            return None
        if device == 'touch' and kind == 1 and code == 330:
            self.touching = bool(value)
        self.last = now
        if self.release_at is not None:
            self.release_at = now + 0.25
        return 'wake' if self.dark else None

    def tick(self, now, action=None):
        if self.restore_pending:
            self.wake(now)
        if (self.release_at is not None and now >= self.release_at
                and (not self.touching or now > self.release_at + 8)):
            self._release_cover()
            self.release_at = None
        if action == 'wake':
            self.wake(now)
        elif not self.dark and self.release_at is None and (
                action == 'sleep' or now - self.last >= self.idle):
            self.sleep(now)

    def close(self):
        if self.dark or self.restore_pending:
            self.set_b(clamp_brightness(self.saved, self.maximum))
            self.dark = False
            self.restore_pending = False
        self._release_cover()


def _dpms_on():
    try:
        blanked = BLANK.read_text().strip() != '0'
    except OSError:
        blanked = True  # sem leitura, tenta acordar mesmo assim
    if blanked:
        xset('+dpms')
        xset('dpms', 'force', 'on')
        xset('-dpms')


def run():
    inputs = open_inputs()
    drop_privileges()
    cover = Cover()
    xset('s', 'off')
    xset('-dpms')
    ctl = WakeController(
        cover,
        brightness_set=lambda v: set_brightness(v),
        brightness_get=get_brightness,
        dpms_on=_dpms_on,
        maximum=read_maximum())
    ctl.last = time.monotonic()
    requests = []
    for sig, action in [(signal.SIGUSR1, 'sleep'), (signal.SIGUSR2, 'wake'),
                        (signal.SIGTERM, 'stop')]:
        signal.signal(sig, lambda s, f, a=action: requests.append(a))
    buffers = {}
    last_reopen = time.monotonic()
    print('ready', flush=True)
    try:
        while True:
            try:
                ready = select.select(list(inputs), [], [], 0.25)[0] if inputs else []
                if not inputs:
                    time.sleep(0.25)
            except (OSError, ValueError) as exc:
                log('select falhou: %s' % exc)
                ready = []
            now = time.monotonic()
            try:
                HEARTBEAT.write_text(str(int(time.time())))
            except OSError:
                pass
            action = requests.pop(0) if requests else None
            if action == 'stop':
                return
            for fd in ready:
                try:
                    buf = os.read(fd, EVENT.size * 64)
                except BlockingIOError:
                    continue
                except OSError as exc:
                    log('input %s caiu (%s); removendo' % (fd, exc))
                    buf = b''
                if not buf:
                    inputs.pop(fd, None)
                    buffers.pop(fd, None)
                    open_inputs._paths.pop(fd, None)
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    continue
                data = buffers.get(fd, b'') + buf
                whole = len(data) - (len(data) % EVENT.size)
                buffers[fd] = data[whole:]
                for _, _, kind, code, value in EVENT.iter_unpack(data[:whole]):
                    got = ctl.handle_event(inputs.get(fd, 'any'), kind, code, value, now)
                    if got:
                        action = got
            if now - last_reopen >= REOPEN_EVERY:
                last_reopen = now
                inputs = open_inputs(known=inputs)
            try:
                ctl.tick(now, action)
            except Exception as exc:  # laco nunca morre com a tela escura
                log('tick falhou (continuando): %s' % exc)
    finally:
        ctl.close()


if __name__ == '__main__':
    run()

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
  sem os quais /dev/input e o backlight ficam inacessiveis;
- em repouso a capa preta e override_redirect, recebe o foco e faz
  grab de ponteiro E teclado (M19): teclado externo nao digita no
  app focado com a tela escura -- o evento acorda via evdev, como
  qualquer outro. Continua nao sendo bloqueio de sessao (sem senha);
- falha ao escurecer nao consome o idle inteiro (M20): retenta com
  backoff curto; restaurar o brilho tambem retenta com backoff e
  loga uma vez por sequencia de falhas, sem martelar o helper sudo.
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
SLEEP_RETRY = 30.0      # falha ao escurecer: retenta em 30 s, nao em 600
RESTORE_RETRY = 1.0     # falha ao restaurar brilho: no maximo 1 tentativa/s
HEARTBEAT = Path(os.environ.get('NURA_WAKE_HEARTBEAT', '/tmp/nura-wake.heartbeat'))


def log(msg):
    print('nura-wake: %s' % msg, file=sys.stderr, flush=True)


_logged_once = set()


def log_once(origem, msg):
    """Loga uma vez por origem (falha repetida a cada tick nao inunda)."""
    if origem in _logged_once:
        return False
    _logged_once.add(origem)
    log(msg)
    return True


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


class _XSetWindowAttributes(C.Structure):
    _fields_ = [
        ('background_pixmap', C.c_ulong), ('background_pixel', C.c_ulong),
        ('border_pixmap', C.c_ulong), ('border_pixel', C.c_ulong),
        ('bit_gravity', C.c_int), ('win_gravity', C.c_int),
        ('backing_store', C.c_int), ('backing_planes', C.c_ulong),
        ('backing_pixel', C.c_ulong), ('save_under', C.c_int),
        ('event_mask', C.c_long), ('do_not_propagate_mask', C.c_long),
        ('override_redirect', C.c_int), ('colormap', C.c_ulong),
        ('cursor', C.c_ulong),
    ]


_CW_OVERRIDE_REDIRECT = 1 << 9
_GRAB_ASYNC = 1
_REVERT_TO_PARENT = 2


class Cover:
    """Capa preta do repouso: override_redirect + foco + grabs (M19).

    Sem grab de teclado, um teclado externo digitava no app focado
    com a tela escura (e nao acordava pelo X; o wake e via evdev).
    O foco anterior e salvo e restaurado ao acordar. Erros X sao
    logados por um handler proprio: o handler padrao do Xlib mata o
    processo, o que com a tela escura e o pior desfecho (M20) -- ex.:
    restaurar o foco para uma janela que morreu durante o repouso.
    """

    def __init__(self, lib=None):
        lib = lib if lib is not None else C.CDLL('libX11.so.6')
        P, W, I = C.c_void_p, C.c_ulong, C.c_int

        def fn(name, result, *args):
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args
            return f

        self._x_error_handler = None
        set_handler = getattr(lib, 'XSetErrorHandler', None)
        if set_handler is not None:
            handler_type = C.CFUNCTYPE(I, P, P)
            self._x_error_handler = handler_type(
                lambda _dpy, _err: (log_once('x-error',
                                             'erro X ignorado (capa)'), 0)[1])
            set_handler.restype, set_handler.argtypes = P, [handler_type]
            set_handler(self._x_error_handler)

        self.d = fn('XOpenDisplay', P, C.c_char_p)(None)
        if not self.d:
            raise RuntimeError('No display')
        root = fn('XDefaultRootWindow', W, P)(self.d)
        self.w = fn('XCreateSimpleWindow', W, P, W, I, I, C.c_uint, C.c_uint,
                    C.c_uint, W, W)(self.d, root, 0, 0, 1920, 1920, 0, 0, 0)
        # Fora do WM: nada reposiciona nem empilha acima da capa.
        attrs = _XSetWindowAttributes()
        attrs.override_redirect = 1
        fn('XChangeWindowAttributes', I, P, W, W,
           C.POINTER(_XSetWindowAttributes))(
               self.d, self.w, _CW_OVERRIDE_REDIRECT, C.byref(attrs))
        self.show = fn('XMapRaised', I, P, W)
        self.hide = fn('XUnmapWindow', I, P, W)
        self.sync = fn('XSync', I, P, I)
        self.grab = fn('XGrabPointer', I, P, W, I, C.c_uint, I, I, W, W, W)
        self.release = fn('XUngrabPointer', I, P, W)
        self.grab_kbd = fn('XGrabKeyboard', I, P, W, I, I, I, W)
        self.release_kbd = fn('XUngrabKeyboard', I, P, W)
        self.get_focus = fn('XGetInputFocus', I, P, C.POINTER(W),
                            C.POINTER(I))
        self.set_focus = fn('XSetInputFocus', I, P, W, I, W)
        self._active = False
        self._saved_focus = None
        self._saved_revert = _REVERT_TO_PARENT

    def _save_focus(self):
        focus, revert = C.c_ulong(0), C.c_int(_REVERT_TO_PARENT)
        self.get_focus(self.d, C.byref(focus), C.byref(revert))
        # 0=None, 1=PointerRoot: nada concreto para restaurar depois.
        self._saved_focus = focus.value if focus.value > 1 else None
        self._saved_revert = revert.value

    def enable(self):
        if self._active:
            return True
        self._save_focus()
        self.show(self.d, self.w)
        self.sync(self.d, 1)
        self.set_focus(self.d, self.w, _REVERT_TO_PARENT, 0)
        if self.grab(self.d, self.w, 0, 0, _GRAB_ASYNC, _GRAB_ASYNC,
                     0, 0, 0):
            log('XGrabPointer recusado; nao escurecendo')
            self._rollback()
            return False
        if self.grab_kbd(self.d, self.w, 0, _GRAB_ASYNC, _GRAB_ASYNC, 0):
            log('XGrabKeyboard recusado; nao escurecendo')
            self._rollback()
            return False
        self.sync(self.d, 0)
        self._active = True
        return True

    def _rollback(self):
        self.release_kbd(self.d, 0)
        self.release(self.d, 0)
        self.hide(self.d, self.w)
        if self._saved_focus:
            self.set_focus(self.d, self._saved_focus,
                           self._saved_revert, 0)
        self._saved_focus = None
        self.sync(self.d, 0)

    def disable(self):
        if not self._active:
            self.hide(self.d, self.w)
            self.sync(self.d, 1)
            return
        self._active = False
        self._rollback()


class WakeController:
    """Maquina de estados blank/wake, testavel sem hardware."""

    def __init__(self, cover, brightness_set, brightness_get, dpms_on,
                 idle=IDLE, maximum=None, sleep_retry=SLEEP_RETRY,
                 restore_retry=RESTORE_RETRY):
        self.cover = cover
        self.set_b = brightness_set
        self.get_b = brightness_get
        self.dpms_on = dpms_on
        self.idle = idle
        self.maximum = maximum
        self.sleep_retry = sleep_retry
        self.restore_retry = restore_retry
        self.dark = False
        self.saved = DEFAULT_BRIGHTNESS
        self.last = 0.0
        self.down = None
        self.touching = False
        self.release_at = None
        self.restore_pending = False
        self._restore_next = 0.0
        self._restore_logged = False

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
            # Nao consome o idle inteiro (M20): sem atividade nova,
            # retenta apos sleep_retry; atividade atualiza `last` e
            # adia normalmente. Antes, uma falha de hardware so
            # retentava 600 s depois.
            log('sem capa preta; nao escurecendo (tela continua '
                'utilizavel); retentando em %.0f s' % self.sleep_retry)
            self.last = now - self.idle + self.sleep_retry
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
            self._restore_logged = False
            self.release_at = now + 0.35
            print('awake', flush=True)
            return True
        # Nao desiste: continua escuro mas retenta com backoff (o tick
        # roda a cada 0,25 s; sem isso o helper sudo era martelado),
        # com a capa removida para qualquer luz que volte ser visivel.
        # Evento novo (action='wake') retenta na hora, sem esperar.
        self.restore_pending = True
        self._restore_next = now + self.restore_retry
        self._release_cover()
        if not self._restore_logged:
            self._restore_logged = True
            log('restaurar brilho falhou; retentando com backoff')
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
        if self.restore_pending and now >= self._restore_next:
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


def open_cover(factory=None, tries=30, sleep=time.sleep):
    """Abre a capa X com retry: o X pode ainda nao estar pronto (M20).

    Antes, qualquer falha aqui matava o processo antes do laco (o
    supervisor relancava, mas em servico avulso era morte silenciosa
    sem blank). Esgotadas as tentativas, levanta para o supervisor.
    """
    factory = factory or Cover
    for attempt in range(1, tries + 1):
        try:
            return factory()
        except Exception as exc:
            log('abrir capa X falhou (%d/%d): %s' % (attempt, tries, exc))
            if attempt == tries:
                raise
            sleep(1.0)


def run():
    inputs = open_inputs()
    drop_privileges()
    # Sonda pos-drop (M20): sem escrita direta no backlight, o caminho
    # e o helper sudo -- registrar ja na subida, nao so no 1o blank.
    if not os.access(LIGHT, os.W_OK):
        log('sem escrita direta em %s como uid %d; brilho via helper %s '
            '(sudoers) ou grupo video/udev' % (LIGHT, os.getuid(), HELPER))
    cover = open_cover()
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
            except OSError as exc:
                log_once('heartbeat', 'heartbeat falhou: %s' % exc)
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

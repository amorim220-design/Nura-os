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
  loga uma vez por sequencia de falhas, sem martelar o helper sudo;
- o blank e SO do NurArm (CANDW 19/12/2026): com o wake morto, o
  DPMS padrao do Xorg apagou a tela e, ao reacender, o Xorg perdeu
  o toque evdev (sem hotplug) -- desktop sem toque ate reiniciar a
  sessao. Por isso o DPMS/screensaver do Xorg fica desligado sob
  controle daqui (xset com XAUTHORITY, reafirmado periodicamente e
  com retry se a primeira tentativa falhar) e acordar tenta reatar
  o toque via xinput. Instancia unica (flock): servico systemd e
  supervisor do desktop nao disputam capa/brilho ao mesmo tempo;
- log proprio /run/nura/wake.log (padrao nura_log, Etapa A GPU
  19/12/2026): antes tudo ia para stderr -> journal, que nao sobe
  no aparelho, e blank/wake/reataque ficavam invisiveis justamente
  na sessao que precisa provar toque apos acordar. Arquivo 0640
  grupo dev (legivel sem root), teto e carimbo monotonico do
  nura_log; sem o helper, cai para stderr e nunca derruba o blank.
"""
import ctypes as C
import fcntl
import os
import pwd
import re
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
XAUTHORITY_PADRAO = '/run/nura/xauthority'
DEFAULT_LOG = '/run/nura/wake.log'
# Lido na importacao: drop_privileges limpa o ambiente depois.
WAKE_LOG = os.environ.get('NURA_WAKE_LOG', DEFAULT_LOG)

try:
    import nura_log
except ImportError:
    # Instalado: wake em /usr/share/nura/desktop/wake/, helper em
    # /usr/share/nura/src/ (e /usr/share/nura/); no repo, helper em
    # v9/src/. O relativo ../../src cobre os dois layouts sem o
    # instalador precisar copiar nura_log.py para ca. Nunca
    # /run/nura no sys.path (gravavel em runtime).
    _aqui = os.path.dirname(os.path.abspath(__file__))
    for _cand in (os.path.join(_aqui, '..', '..', 'src'),
                  os.path.join(_aqui, '..', '..'),
                  '/usr/share/nura/src', '/usr/share/nura'):
        if os.path.isfile(os.path.join(_cand, 'nura_log.py')):
            sys.path.insert(0, os.path.normpath(_cand))
            break
    try:
        import nura_log
    except ImportError:
        nura_log = None  # log cai para stderr; blank nao pode cair
DPMS_REAFIRMA = 60.0    # reafirma "sem DPMS do Xorg" a cada minuto


def ensure_x_env(environ=None, cookie=XAUTHORITY_PADRAO):
    """DISPLAY/XAUTHORITY para xset e capa: sem cookie o Xorg
    autenticado (-auth, sem -ac) recusa e o DPMS padrao volta a
    mandar no blank (CANDW). Mesmo caminho de nura-shell/LD36."""
    environ = os.environ if environ is None else environ
    environ.setdefault('DISPLAY', ':0')
    if not environ.get('XAUTHORITY') and os.path.exists(cookie):
        environ['XAUTHORITY'] = cookie
    return environ


def log(msg):
    """Log proprio /run/nura/wake.log (nura_log); nunca levanta.

    0640 grupo dev: o diagnostico (dev, sem root) le blank/wake/
    reataque apos a sessao. Stdout do nura_log e descartado pela
    unidade (StandardOutput=null) e pelo supervisor do desktop
    (DEVNULL); quem vale e o arquivo. Sem helper, stderr.
    """
    if nura_log is not None:
        try:
            nura_log.write_log('wake', msg, path=WAKE_LOG)
            return
        except Exception:
            pass
    print('nura-wake: %s' % msg, file=sys.stderr, flush=True)


def _prepare_log_file(path=None, uid=None, gid=None):
    """Garante wake.log gravavel/legivel por dev apos o drop.

    Se o processo nasce root, as primeiras linhas criam o arquivo
    root:dev 0640 -- grupo so le, e apos drop_privileges o dev nao
    conseguiria mais anexar (o log pararia em silencio). Antes do
    drop, entrega o arquivo ao dev. Como dev (unidade/supervisor)
    so confirma modo. Nunca levanta; retorna True se preparou.
    """
    path = WAKE_LOG if path is None else path
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, mode=0o750, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        try:
            os.fchmod(fd, 0o640)
            if uid is None and os.geteuid() == 0:
                user = pwd.getpwnam('dev')
                uid, gid = user.pw_uid, user.pw_gid
            if uid is not None:
                os.fchown(fd, uid, -1 if gid is None else gid)
        finally:
            os.close(fd)
        return True
    except (OSError, KeyError):
        return False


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
    # Preserva o cookie da sessao: limpar o ambiente sem XAUTHORITY
    # deixava xset/capa recusados pelo Xorg autenticado (CANDW).
    xauthority = os.environ.get('XAUTHORITY')
    display = os.environ.get('DISPLAY', ':0')
    os.environ.clear()
    os.environ.update(DISPLAY=display, HOME=user.pw_dir,
                      PATH='/usr/bin:/usr/sbin:/bin:/sbin')
    if xauthority:
        os.environ['XAUTHORITY'] = xauthority
    ensure_x_env()


def xset(*args, runner=None):
    """DPMS via xset onde ele estiver; falha vira log, nunca excecao."""
    runner = runner or subprocess.run
    exe = shutil.which('xset') or '/usr/bin/xset'
    try:
        rc = runner([exe, *args], timeout=3).returncode
    except (OSError, subprocess.SubprocessError) as exc:
        log('xset %s falhou: %s' % (' '.join(args), exc))
        return False
    if rc != 0:
        # Antes o rc era ignorado: xset recusado (sem XAUTHORITY)
        # deixava o DPMS padrao ligado sem nenhum sinal (CANDW).
        log('xset %s retornou %s (DISPLAY/XAUTHORITY?)'
            % (' '.join(args), rc))
        return False
    return True


def disable_dpms(runner=None):
    """Blank so do NurArm: desliga screensaver e DPMS do Xorg.

    Se o Xorg apagar por DPMS, ao reacender ele perde o toque evdev
    sem hotplug (CANDW) e nao ha wake que reate. Retorna True so se
    os dois comandos foram aceitos; quem chama retenta periodicamente.
    """
    ensure_x_env()
    ok_s = xset('s', 'off', runner=runner)
    ok_dpms = xset('-dpms', runner=runner)
    return ok_s and ok_dpms


def xinput_touch_ids(listing):
    """Ids dos dispositivos de toque na saida de `xinput list`."""
    ids = []
    for line in listing.splitlines():
        low = line.lower()
        if 'touch' in low or 'synaptics' in low:
            m = re.search(r'id=(\d+)', line)
            if m:
                ids.append(m.group(1))
    return ids


def reenable_touch(runner=None, which=shutil.which):
    """Reata o toque no X apos acordar (best-effort, nunca levanta).

    Se o Xorg descartou o evdev no blank, o dispositivo nem aparece
    no xinput e isto nao resolve -- a defesa real e nao deixar o
    DPMS apagar (disable_dpms). Se ele so ficou desabilitado, o
    `xinput enable` devolve o toque sem reiniciar a sessao.
    """
    runner = runner or subprocess.run
    exe = which('xinput')
    if not exe:
        # Silencio aqui ja custou diagnostico (Etapa A): sem o
        # binario o reataque nem tenta, e isso tem que estar no log.
        log_once('xinput-ausente',
                 'xinput ausente: reataque do toque indisponivel '
                 '(binario nao encontrado no PATH)')
        return 0
    ensure_x_env()
    try:
        listing = runner([exe, 'list'], timeout=3,
                         capture_output=True, text=True).stdout or ''
    except (OSError, subprocess.SubprocessError) as exc:
        log('reataque xinput: list falhou: %s' % exc)
        return 0
    ids = xinput_touch_ids(listing)
    if not ids:
        # Assinatura do Xorg que descartou o evdev no blank: nem
        # aparece no xinput. Registrar separa isso de "reataque ok
        # mas toque morto" na leitura pos-sessao.
        log('reataque xinput: nenhum dispositivo de toque na '
            'listagem (Xorg descartou o evdev?)')
        return 0
    reatados = []
    for dev_id in ids:
        try:
            if runner([exe, 'enable', dev_id],
                      timeout=3).returncode == 0:
                reatados.append(dev_id)
            else:
                log('reataque xinput: enable %s recusado' % dev_id)
        except (OSError, subprocess.SubprocessError) as exc:
            log('reataque xinput: enable %s falhou: %s' % (dev_id, exc))
    if reatados:
        log('reataque xinput: toque reatado (%d dispositivo(s), '
            'id=%s)' % (len(reatados), ','.join(reatados)))
    return len(reatados)


def acquire_single_instance(paths=None):
    """Flock exclusivo: servico + supervisor nao rodam dois wakes.

    Retorna o arquivo do lock (manter aberto) ou None se outra
    instancia ja esta viva. Sem diretorio gravavel, segue sem lock
    (melhor dois wakes que nenhum) e registra.
    """
    paths = paths or [os.environ.get('NURA_WAKE_LOCK',
                                     '/run/nura/nura-wake.lock'),
                      '/tmp/nura-wake.lock']
    for path in paths:
        try:
            fh = open(path, 'a+')
        except OSError:
            continue
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except OSError:
            fh.close()
            return None
    log('sem lock de instancia unica gravavel; seguindo mesmo assim')
    return True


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
        log('blank: tela escura (brilho salvo %s)' % self.saved)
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
            log('wake: brilho restaurado para %s' % target)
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
    ensure_x_env()
    try:
        blanked = BLANK.read_text().strip() != '0'
    except OSError:
        blanked = True  # sem leitura, tenta acordar mesmo assim
    if blanked:
        xset('+dpms')
        xset('dpms', 'force', 'on')
        xset('-dpms')
        # O blank do Xorg pode ter derrubado o toque evdev (CANDW).
        reenable_touch()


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
    ensure_x_env()
    lock = acquire_single_instance()
    if lock is None:
        log('outra instancia do wake ja esta viva; saindo')
        return
    inputs = open_inputs()
    _prepare_log_file()  # antes do drop: wake.log fica do dev
    drop_privileges()
    ensure_x_env()
    # Sonda pos-drop (M20): sem escrita direta no backlight, o caminho
    # e o helper sudo -- registrar ja na subida, nao so no 1o blank.
    if not os.access(LIGHT, os.W_OK):
        log('sem escrita direta em %s como uid %d; brilho via helper %s '
            '(sudoers) ou grupo video/udev' % (LIGHT, os.getuid(), HELPER))
    cover = open_cover()
    # Blank sob controle NurArm desde a subida; se o xset falhar
    # (X ainda subindo, cookie), o laco reafirma a cada minuto --
    # antes era uma tentativa unica com rc ignorado (CANDW).
    dpms_ok = disable_dpms()
    if not dpms_ok:
        log('nao consegui desligar o DPMS do Xorg na subida; '
            'reafirmando periodicamente')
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
    last_dpms = last_reopen
    log('ready: blank/wake sob controle NurArm (idle %ss, log %s)'
        % (IDLE, WAKE_LOG))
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
                log('stop: encerrando (SIGTERM)')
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
            if not ctl.dark and now - last_dpms >= DPMS_REAFIRMA:
                # Reafirma: algo pode ter religado o DPMS, ou a
                # tentativa da subida falhou. Com a tela escura pelo
                # blank NurArm nao mexe (quem acorda e o evento).
                last_dpms = now
                if disable_dpms():
                    if not dpms_ok:
                        dpms_ok = True
                        log('DPMS do Xorg desligado (blank so NurArm)')
                elif dpms_ok:
                    dpms_ok = False
                    log('DPMS do Xorg voltou/falhou; retentando')
            try:
                ctl.tick(now, action)
            except Exception as exc:  # laco nunca morre com a tela escura
                log('tick falhou (continuando): %s' % exc)
    finally:
        ctl.close()


if __name__ == '__main__':
    run()

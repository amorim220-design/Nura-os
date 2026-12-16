"""Temporary playback relay. Only accept commands from the desktop owner."""
import ctypes as C
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import time


# Children are registered at creation so a SIGTERM landing between
# Popen and the caller's assignment cannot orphan them (M16).
_LIVE_CHILDREN = []


def _register(proc):
    _LIVE_CHILDREN.append(proc)
    return proc


def _unregister(proc):
    if proc in _LIVE_CHILDREN:
        _LIVE_CHILDREN.remove(proc)

# B6: the ALSA sink must not inherit the service environment or keep
# more privilege than it needs. Only the variables the BlueALSA/ALSA
# stack actually reads are forwarded; LD_PRELOAD, SSH_AUTH_SOCK and
# friends never reach parec/the sink/the linking child.
_CHILD_ENV_ALLOW = ('ALSA_CONFIG_PATH', 'ALSA_CONFIG_DIR',
                    'DBUS_SYSTEM_BUS_ADDRESS', 'LD36_SESSION_DIR',
                    'LD36_ALLOW_FIRST_PAIR')


def _child_env(home, environ=None):
    environ = os.environ if environ is None else environ
    env = dict(HOME=str(home), PATH='/usr/bin:/bin', LANG='C.UTF-8')
    for key in _CHILD_ENV_ALLOW:
        if environ.get(key):
            env[key] = environ[key]
    return env


def _sink_identity(environ=None, euid=None):
    """Optional dedicated sink user/group (B6), off unless configured.

    LD36_SINK_UID/LD36_SINK_GID must be set together, be non-root
    ints, and be reachable from the current euid (root may drop to
    any uid; an unprivileged service may only re-assert its own).
    Misconfiguration raises instead of silently running privileged:
    ALSA/BlueALSA device permissions for the dedicated user are a
    deployment decision, so this stays opt-in.
    """
    environ = os.environ if environ is None else environ
    uid, gid = environ.get('LD36_SINK_UID'), environ.get('LD36_SINK_GID')
    if uid is None and gid is None:
        return {}
    try:
        uid, gid = int(uid), int(gid)
    except (TypeError, ValueError):
        raise ValueError('LD36_SINK_UID/GID must both be ints')
    if uid <= 0 or gid < 0:
        raise ValueError('LD36_SINK_UID must be non-root')
    if euid is None:
        euid = os.geteuid()
    if euid != 0 and uid != euid:
        raise ValueError('cannot drop sink to another uid unprivileged')
    return dict(user=uid, group=gid, extra_groups=[])


def fresh(root, now):
    try:
        stamp = float((root / 'live').read_text().split()[-1])
        return not (root / 'stop').exists() and 0 <= now - stamp < 9
    except (OSError, ValueError, IndexError):
        return False


def _alsa_signatures(lib):
    """Declared ctypes signatures (M17), as in audio_reconnect.py."""
    lib.snd_pcm_open.argtypes = [C.POINTER(C.c_void_p), C.c_char_p,
                                 C.c_int, C.c_int]
    lib.snd_pcm_open.restype = C.c_int
    lib.snd_pcm_format_value.argtypes = [C.c_char_p]
    lib.snd_pcm_format_value.restype = C.c_int
    lib.snd_pcm_set_params.argtypes = ([C.c_void_p] + [C.c_int] * 5
                                       + [C.c_uint])
    lib.snd_pcm_set_params.restype = C.c_int
    lib.snd_pcm_writei.argtypes = [C.c_void_p, C.c_void_p, C.c_ulong]
    lib.snd_pcm_writei.restype = C.c_long
    lib.snd_pcm_recover.argtypes = [C.c_void_p, C.c_int, C.c_int]
    lib.snd_pcm_recover.restype = C.c_int
    lib.snd_pcm_close.argtypes = [C.c_void_p]
    lib.snd_pcm_close.restype = C.c_int


def stream():
    lib = C.CDLL('libasound.so.2')
    _alsa_signatures(lib)
    pcm = C.c_void_p()
    def check(result):
        if result < 0:
            raise RuntimeError(result)
    check(lib.snd_pcm_open(C.byref(pcm), b'mira', 0, 0))
    try:
        check(lib.snd_pcm_set_params(pcm, lib.snd_pcm_format_value(b'S16_LE'),
                                     3, 2, 48000, 0, 120000))
        while True:
            data = sys.stdin.buffer.read(3840)
            if len(data) != 3840:
                return
            buf = (C.c_char * len(data)).from_buffer_copy(data)
            base = C.addressof(buf)
            count = 0
            failures = 0
            while count < 960:
                n = lib.snd_pcm_writei(pcm, base + count*4, 960-count)
                if n <= 0:
                    # Bounded ALSA recovery instead of dying on the
                    # first xrun (same policy as audio_reconnect).
                    failures += 1
                    if failures > 5 or lib.snd_pcm_recover(pcm, int(n), 1) < 0:
                        raise RuntimeError(n)
                    continue
                failures = 0
                count += n
    finally:
        lib.snd_pcm_close(pcm)


def relay(app, uid, gid):
    c = app / 'client'
    env = dict(HOME=str(c), XDG_RUNTIME_DIR=str(c), PULSE_SERVER='unix:'+str(c/'socket'),
               PATH='/usr/bin:/bin')
    source = _register(sp.Popen([str(app/'usr/bin/parec'), '--device=tv.monitor', '--raw',
                       '--format=s16le', '--rate=48000', '--channels=2',
                       '--latency-msec=60'], cwd=c, env=env, user=uid, group=gid,
                      extra_groups=[], stdout=sp.PIPE, stderr=sp.DEVNULL))
    try:
        sink = _register(sp.Popen(
            [sys.executable,'-IB',__file__,'play'], stdin=source.stdout,
            cwd=c, env=_child_env(c), stderr=sp.DEVNULL,
            **_sink_identity()))
    except BaseException:
        source.kill()
        source.wait()
        _unregister(source)
        raise
    finally:
        source.stdout.close()
    return source, sink


def stop(children):
    """Kill and reap children; never raise into the server loop (M16)."""
    for p in children:
        if p is None:
            continue
        try:
            _unregister(p)
        except Exception:
            pass
        try:
            if p.poll() is None:
                p.kill()
        except Exception:
            pass
        for _ in range(2):
            try:
                p.wait(timeout=2)
                break
            except Exception:
                try:
                    p.kill()
                except Exception:
                    break
    return ()


COMMANDS = (b'status', b'start', b'stop')


def _peer_uid(conn):
    """SO_PEERCRED uid, or None on a short/failed credential read."""
    try:
        data = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    except OSError:
        return None
    if len(data) < 12:
        return None
    return struct.unpack_from('3i', data)[1]


def _read_command(conn, deadline_s=0.5):
    """Read one toggle command with framing (M16), as audio_reconnect."""
    buf = b''
    end = time.monotonic() + deadline_s
    while buf not in COMMANDS:
        if buf and not any(cmd.startswith(buf) for cmd in COMMANDS):
            return b''
        remaining = end - time.monotonic()
        if remaining <= 0:
            return b''
        try:
            conn.settimeout(remaining)
            chunk = conn.recv(16 - len(buf))
        except OSError:
            return b''
        if not chunk:
            return b''
        buf += chunk
        if len(buf) > 16:
            return b''
    return buf


def _remove_stale_socket(path):
    """Remove a dead leftover toggle socket; never a regular file."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(mode):
        raise RuntimeError('toggle path is not a socket: %s' % path)
    probe = socket.socket(socket.AF_UNIX)
    probe.settimeout(0.5)
    try:
        probe.connect(str(path))
    except OSError:
        probe.close()
        os.unlink(path)
        return
    probe.close()
    raise RuntimeError('toggle socket already served: %s' % path)


def _bind_toggle(s, path, owner):
    """Bind private from birth: restrictive umask before bind (M16)."""
    old_umask = os.umask(0o077)
    try:
        s.bind(str(path))
    finally:
        os.umask(old_umask)
    bound_inode = os.lstat(path).st_ino
    os.chmod(path, 0o600)
    os.chown(path, owner.st_uid, owner.st_gid)
    return bound_inode


def serve(app, video):
    owner = (app/'client').stat()
    if owner.st_uid == 0:
        # Real validation, not assert: it must survive python -O (M16).
        raise RuntimeError('toggle owner must not be root')
    children = ()
    state = 'idle'
    last = 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    path = app/'toggle'
    _remove_stale_socket(path)
    with socket.socket(socket.AF_UNIX) as s:
        bound_inode = _bind_toggle(s, path, owner)
        s.listen(3)
        s.settimeout(0.35)
        try:
            while True:
                now = time.monotonic()
                ok = fresh(video, now) and Path('/sys/kernel/config/usb_gadget/ld36_trial').exists()
                if children and (not ok or now-last > 3 or any(p.poll() is not None for p in children)):
                    children = stop(children)
                    state = 'error' if ok else 'idle'
                try:
                    conn, _ = s.accept()
                    with conn:
                        if _peer_uid(conn) != owner.st_uid:
                            continue
                        msg = _read_command(conn)
                        reply = None
                        try:
                            if msg == b'status':
                                last = time.monotonic()
                            elif msg == b'stop':
                                children = stop(children)
                                state = 'idle'
                            elif msg == b'start' and ok and not children and time.monotonic()-last < 2:
                                # Relay failure is a state, not a crash.
                                try:
                                    children = relay(app, owner.st_uid,
                                                     owner.st_gid)
                                    state = 'live'
                                except Exception as e:
                                    print('relay failed', repr(e),
                                          file=sys.stderr, flush=True)
                                    children = ()
                                    state = 'error'
                            elif not msg:
                                reply = b'error'
                        except Exception as e:
                            print('toggle failed', repr(e),
                                  file=sys.stderr, flush=True)
                            state = 'error'
                        conn.sendall(reply or
                                     (state.encode() if ok else b'blocked'))
                except OSError:
                    continue
        finally:
            stop(children)
            stop(tuple(_LIVE_CHILDREN))  # anything registered mid-flight
            try:
                if os.lstat(path).st_ino == bound_inode:
                    os.unlink(path)
            except OSError:
                pass


if __name__ == '__main__':
    if sys.argv[1:] == ['play']:
        stream()
    else:
        serve(Path(sys.argv[1]), Path(sys.argv[2]))

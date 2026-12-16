"""Temporary playback relay. Only accept commands from the desktop owner."""
import ctypes as C
import os
from pathlib import Path
import signal
import re
import shutil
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


def _mark_live(live_path):
    if live_path is not None:
        try:
            Path(live_path).write_text(repr(time.monotonic()))
        except OSError:
            pass


def _live_fresh(live_path, since, now, window=4):
    """True only if PCM was written after `since` and within `window`s."""
    try:
        stamp = float(Path(live_path).read_text())
    except (OSError, ValueError):
        return False
    return since <= stamp <= now and now - stamp < window


def _alsa_signatures(lib):
    """Declared ctypes signatures (M17): without them pointers and
    snd_pcm_sframes_t returns are truncated on 64-bit by default."""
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


def stream(live_path=None):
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
        blocks = 0
        failures = 0
        while True:
            data = sys.stdin.buffer.read(3840)
            if len(data) != 3840:
                return
            # One buffer, offset pointer per partial write: no slice
            # copies and the declared c_void_p signature is honoured.
            buf = (C.c_char * len(data)).from_buffer_copy(data)
            base = C.addressof(buf)
            count = 0
            while count < 960:
                n = lib.snd_pcm_writei(pcm, base + count*4, 960-count)
                if n <= 0:
                    # XRUN/suspend is recoverable; only give up after a
                    # bounded run of failures without any progress.
                    failures += 1
                    if failures > 5:
                        raise RuntimeError(n)
                    print('alsa recover', n, failures, file=sys.stderr, flush=True)
                    if lib.snd_pcm_recover(pcm, int(n), 1) < 0:
                        raise RuntimeError(n)
                    continue
                failures = 0
                count += n
            blocks += 1
            if blocks == 1 or blocks % 25 == 0:
                # 'live' means PCM actually reached the device, and the
                # stamp doubles as the flow watchdog for serve().
                _mark_live(live_path)
    finally:
        lib.snd_pcm_close(pcm)


def _log_file(app):
    """Bounded stderr log for relay children; never DEVNULL the cause."""
    path = app / 'audio.log'
    try:
        if path.exists() and path.stat().st_size > 65536:
            path.write_bytes(path.read_bytes()[-32768:])
    except OSError:
        pass
    return open(path, 'ab')


def relay(app, uid, gid):
    c = app / 'client'
    env = dict(HOME=str(c), XDG_RUNTIME_DIR=str(c), PULSE_SERVER='unix:'+str(c/'socket'),
               PATH='/usr/bin:/bin')
    live = app / 'audio-live'
    try:
        live.unlink()
    except OSError:
        pass
    log = _log_file(app)
    try:
        source = _register(sp.Popen([str(app/'usr/bin/parec'), '--device=tv.monitor', '--raw',
                           '--format=s16le', '--rate=48000', '--channels=2',
                           '--latency-msec=60'], cwd=c, env=env, user=uid, group=gid,
                          extra_groups=[], stdout=sp.PIPE, stderr=log))
        try:
            sink = _register(sp.Popen(
                [sys.executable,'-IB',__file__,'play',str(live)],
                stdin=source.stdout, cwd=c, env=_child_env(c),
                stderr=log, **_sink_identity()))
        except BaseException:
            source.kill()
            source.wait()
            _unregister(source)
            raise
        finally:
            source.stdout.close()
    finally:
        log.close()
    return source, sink


def stop(children):
    """Kill and reap children; never raise into the server loop."""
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


def run(*args, limit=5):
    if limit <= 0:
        return ''
    try:
        result = sp.run(args, stdout=sp.PIPE, stderr=sp.PIPE, text=True,
                        timeout=limit, check=False,
                        env=dict(os.environ,
                                 PATH='/usr/sbin:/usr/bin:/sbin:/bin'))
    except (OSError, ValueError, sp.TimeoutExpired) as e:
        print('run failed', args[0], repr(e), file=sys.stderr, flush=True)
        return ''
    if result.returncode and result.stderr:
        print('run stderr', args[0], result.stderr[-500:],
              file=sys.stderr, flush=True)
    return result.stdout


def _fixed_which(name):
    """Resolve a system tool on a fixed PATH, never the inherited one."""
    return shutil.which(name, path='/usr/sbin:/usr/bin:/sbin:/bin')


def _known_device(rows, address, name):
    """bluetoothctl devices row; the receiver name may contain spaces."""
    return any(row.split(None, 2) == ['Device', address, name]
               for row in rows.splitlines())


def connect(base=None, deadline_s=30, allow_pair=None):
    """Reconnect the pinned receiver, bounded by a global deadline.

    All session files are resolved once under an absolute base
    (LD36_SESSION_DIR or the launch cwd), busctl comes from a fixed
    PATH and bluetoothctl must exist and be executable there (M15).
    First pairing (Just Works, no confirmation possible on this
    channel) only happens with explicit LD36_ALLOW_FIRST_PAIR=1.
    """
    base = Path(base or os.environ.get('LD36_SESSION_DIR')
                or Path.cwd()).resolve()
    end = time.monotonic() + deadline_s

    def budget(limit):
        return min(limit, end - time.monotonic())

    try:
        address = (base / 'target').read_text().strip().upper()
    except OSError:
        return False
    if not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', address):
        return False
    alsa_path = os.environ.get('ALSA_CONFIG_PATH')
    bus_address = os.environ.get('DBUS_SYSTEM_BUS_ADDRESS')
    if not alsa_path or not bus_address:
        return False
    try:
        if address not in Path(alsa_path).read_text().upper():
            return False
    except OSError:
        return False
    path = '/org/bluealsa/hci0/dev_'+address.replace(':','_')+'/a2dpsrc/sink'
    busctl = _fixed_which('busctl')

    def ready():
        if not busctl or budget(5) <= 0:
            return False
        result = run(busctl, '--address='+bus_address,
                     'get-property', 'org.bluealsa', path,
                     'org.bluealsa.PCM1', 'Rate', limit=budget(5))
        return result.strip() == 'u 48000'

    if ready():
        return True
    ctl_path = base / 'tree/usr/bin/bluetoothctl'
    if not (ctl_path.is_file() and os.access(ctl_path, os.X_OK)):
        return False
    ctl = str(ctl_path)
    try:
        name = (base / 'receiver-name').read_text().strip()
    except OSError:
        return False
    if not name:
        return False

    def known():
        return (budget(5) > 0
                and _known_device(run(ctl, 'devices', limit=budget(5)),
                                  address, name))

    if not known() and budget(10) > 0:
        run(ctl, '--timeout', '7', 'scan', 'bredr', limit=budget(10))
    if not known():
        return False
    info = run(ctl, 'info', address, limit=budget(5)) if budget(5) > 0 else ''
    if not re.search(r'(?m)^\s*Paired: yes', info):
        if allow_pair is None:
            allow_pair = os.environ.get('LD36_ALLOW_FIRST_PAIR') == '1'
        if not allow_pair:
            print('first pairing refused: set LD36_ALLOW_FIRST_PAIR=1 '
                  'to confirm the receiver', file=sys.stderr, flush=True)
            return False
        if budget(13) > 0:
            run(ctl, '--agent', 'NoInputNoOutput', '--timeout', '10',
                'pair', address, limit=budget(13))
    if not ready() and budget(12) > 0:
        run(ctl, '--timeout', '9', 'connect', address, 'a2dp-sink',
            limit=budget(12))
    for _ in range(6):
        if ready():
            return True
        if budget(1) <= 0:
            break
        time.sleep(min(.3, budget(1)))
    return False


def cancel_link(p, grace=0.5):
    """Stop a linking process group; never raise into the server loop.

    SIGTERM first so bluetoothctl can drop the attempt cleanly;
    SIGKILL only after the grace period (M15).
    """
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        p.wait(timeout=grace)
        return
    except Exception:
        pass
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        p.wait(timeout=2)
    except Exception:
        pass


def _remove_stale_socket(path):
    """Remove a leftover toggle socket so the next bind cannot EADDRINUSE.

    Only a socket that refuses connections is removed. A regular file is
    never deleted, and a socket with a live server behind it is an error.
    """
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
        os.unlink(path)  # dead socket from a previous run
        return
    probe.close()
    raise RuntimeError('toggle socket already served: %s' % path)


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
    """Read one toggle command with framing (M16).

    A single recv(16) assumed the command arrives whole; a fragmented
    'sta'+'tus' was silently ignored. Accumulate until a known
    command is complete, the bytes stop being a prefix of one, EOF,
    or the deadline passes. Returns b'' for anything invalid.
    """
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


def _bind_toggle(s, path, owner):
    """Bind the toggle socket private from birth (M16).

    Restrictive umask before bind closes the window where the socket
    existed with default permissions until the chmod landed.
    """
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
    linking = None
    relay_since = 0
    live_since = None
    restart_at = None
    backoff = 1
    live = app / 'audio-live'
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    path = app/'toggle'
    _remove_stale_socket(path)
    with socket.socket(socket.AF_UNIX) as s:
        bound_inode = _bind_toggle(s, path, owner)
        s.listen(3)
        s.settimeout(0.35)

        def start_relay(now):
            # A relay failure (missing parec, fork error) is a state,
            # not a server crash (M16).
            nonlocal children, relay_since, live_since, state
            nonlocal restart_at, backoff
            try:
                children = relay(app, owner.st_uid, owner.st_gid)
            except Exception as e:
                print('relay failed', repr(e), file=sys.stderr, flush=True)
                children, live_since = (), None
                state = 'error'
                restart_at = now + backoff
                backoff = min(backoff * 2, 30)
                return False
            relay_since, live_since = now, None
            state = 'starting'  # live only after PCM flows
            return True

        try:
            while True:
                now = time.monotonic()
                ok = fresh(video, now) and Path('/sys/kernel/config/usb_gadget/ld36_trial').exists()
                if linking is not None:
                    if not ok or now-last > 3:
                        cancel_link(linking)
                        _unregister(linking)
                        linking, state = None, 'idle'
                    elif linking.poll() is not None:
                        if linking.returncode == 0:
                            start_relay(now)
                        else:
                            state = 'error'
                        _unregister(linking)
                        linking = None
                if children:
                    flowing = _live_fresh(live, relay_since, now)
                    if flowing and live_since is None:
                        live_since = now
                        state = 'live'
                    if live_since is not None and now-live_since > 10:
                        backoff = 1  # sustained live resets the penalty
                    stalled = (not flowing and
                               now-relay_since > (5 if live_since is None else 4))
                    if not ok or now-last > 3 or any(p.poll() is not None for p in children) or stalled:
                        children = stop(children)
                        live_since = None
                        if ok and now-last <= 3:
                            # Died or stalled mid-session: restart with
                            # backoff instead of waiting for a new toggle.
                            state = 'error'
                            restart_at = now + backoff
                            backoff = min(backoff*2, 30)
                        else:
                            state = 'idle'
                            restart_at = None
                if (restart_at is not None and now >= restart_at and ok
                        and not children and linking is None and now-last < 2):
                    restart_at = None
                    start_relay(now)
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
                                if linking is not None:
                                    cancel_link(linking)
                                    _unregister(linking)
                                    linking = None
                                children = stop(children)
                                live_since = None
                                restart_at = None
                                backoff = 1
                                state = 'idle'
                            elif msg == b'start' and ok and not children and linking is None and time.monotonic()-last < 2:
                                restart_at = None
                                log = _log_file(app)
                                try:
                                    linking = _register(sp.Popen(
                                        [sys.executable,'-IB',__file__,'connect'],
                                        start_new_session=True,stderr=log,
                                        env=_child_env(os.environ.get('HOME')
                                                       or app/'client')))
                                finally:
                                    log.close()
                                state = 'starting'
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
            if linking is not None:
                cancel_link(linking)
            stop(children)
            stop(tuple(_LIVE_CHILDREN))  # anything registered mid-flight
            try:
                if os.lstat(path).st_ino == bound_inode:
                    os.unlink(path)
            except OSError:
                pass


if __name__ == '__main__':
    if sys.argv[1:] == ['connect']:
        sys.exit(0 if connect() else 1)
    elif sys.argv[1:2] == ['play']:
        stream(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        serve(Path(sys.argv[1]), Path(sys.argv[2]))

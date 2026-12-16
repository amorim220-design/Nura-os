"""Temporary playback relay. Only accept commands from the desktop owner."""
import ctypes as C
import os
from pathlib import Path
import signal
import re
import socket
import stat
import struct
import subprocess as sp
import sys
import time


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


def stream(live_path=None):
    lib = C.CDLL('libasound.so.2')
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
            count = 0
            while count < 960:
                n = lib.snd_pcm_writei(pcm, data[count*4:], C.c_ulong(960-count))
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
        source = sp.Popen([str(app/'usr/bin/parec'), '--device=tv.monitor', '--raw',
                           '--format=s16le', '--rate=48000', '--channels=2',
                           '--latency-msec=60'], cwd=c, env=env, user=uid, group=gid,
                          extra_groups=[], stdout=sp.PIPE, stderr=log)
        try:
            sink = sp.Popen([sys.executable,'-IB',__file__,'play',str(live)],
                            stdin=source.stdout, stderr=log)
        except Exception:
            source.kill()
            source.wait()
            raise
        finally:
            source.stdout.close()
    finally:
        log.close()
    return source, sink


def stop(children):
    """Kill and reap children; never raise into the server loop."""
    for p in children:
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
    try:
        result = sp.run(args, stdout=sp.PIPE, stderr=sp.PIPE, text=True,
                        timeout=limit, check=False)
    except (OSError, sp.TimeoutExpired) as e:
        print('run failed', args[0], repr(e), file=sys.stderr, flush=True)
        return ''
    if result.returncode and result.stderr:
        print('run stderr', args[0], result.stderr[-500:],
              file=sys.stderr, flush=True)
    return result.stdout


def connect():
    # The paired receiver is pinned in the private session, never in the sources.
    address = Path('target').read_text().strip().upper()
    if not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', address):
        return False
    if address not in Path(os.environ['ALSA_CONFIG_PATH']).read_text().upper():
        return False
    path = '/org/bluealsa/hci0/dev_'+address.replace(':','_')+'/a2dpsrc/sink'
    def ready():
        result = run('busctl','--address='+os.environ['DBUS_SYSTEM_BUS_ADDRESS'],
                     'get-property','org.bluealsa',path,'org.bluealsa.PCM1','Rate')
        return result.strip() == 'u 48000'
    if ready():
        return True
    ctl = str(Path.cwd()/'tree/usr/bin/bluetoothctl')
    def known():
        return any(row.split() == ['Device',address,Path('receiver-name').read_text().strip()]
                   for row in run(ctl,'devices').splitlines())
    if not known():
        run(ctl,'--timeout','7','scan','bredr',limit=10)
    if not known():
        return False
    info = run(ctl,'info',address)
    if not re.search(r'(?m)^\s*Paired: yes',info):
        run(ctl,'--agent','NoInputNoOutput','--timeout','10','pair',address,limit=13)
    if not ready():
        run(ctl,'--timeout','9','connect',address,'a2dp-sink',limit=12)
    for _ in range(6):
        if ready():
            return True
        time.sleep(.3)
    return False


def cancel_link(p):
    """Kill a linking process group; never raise into the server loop."""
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


def serve(app, video):
    owner = (app/'client').stat()
    assert owner.st_uid != 0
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
        s.bind(str(path))
        bound_inode = os.lstat(path).st_ino
        os.chmod(path, 0o600)
        os.chown(path, owner.st_uid, owner.st_gid)
        s.listen(3)
        s.settimeout(0.35)
        try:
            while True:
                now = time.monotonic()
                ok = fresh(video, now) and Path('/sys/kernel/config/usb_gadget/ld36_trial').exists()
                if linking is not None:
                    if not ok or now-last > 3:
                        cancel_link(linking)
                        linking, state = None, 'idle'
                    elif linking.poll() is not None:
                        if linking.returncode == 0:
                            children = relay(app,owner.st_uid,owner.st_gid)
                            relay_since, live_since = now, None
                            state = 'starting'  # live only after PCM flows
                        else:
                            state = 'error'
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
                    children = relay(app,owner.st_uid,owner.st_gid)
                    relay_since, live_since = now, None
                    state = 'starting'
                try:
                    conn, _ = s.accept()
                    with conn:
                        conn.settimeout(0.1)
                        if struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1] != owner.st_uid:
                            continue
                        msg = conn.recv(16)
                        if msg == b'status':
                            last = time.monotonic()
                        elif msg == b'stop':
                            if linking is not None:
                                cancel_link(linking)
                                linking = None
                            children = stop(children)
                            live_since = None
                            restart_at = None
                            backoff = 1
                            state = 'idle'
                        elif msg == b'start' and ok and not children and linking is None and now-last < 2:
                            restart_at = None
                            log = _log_file(app)
                            try:
                                linking = sp.Popen([sys.executable,'-IB',__file__,'connect'],
                                                   start_new_session=True,stderr=log)
                            finally:
                                log.close()
                            state = 'starting'
                        conn.sendall(state.encode() if ok else b'blocked')
                except OSError:
                    continue
        finally:
            if linking is not None:
                cancel_link(linking)
            stop(children)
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

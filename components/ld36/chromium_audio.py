"""Temporary playback relay. Only accept commands from the desktop owner."""
import ctypes as C
import os
from pathlib import Path
import signal
import socket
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


def stream():
    lib = C.CDLL('libasound.so.2')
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
            count = 0
            while count < 960:
                n = lib.snd_pcm_writei(pcm, data[count*4:], C.c_ulong(960-count))
                if n <= 0:
                    raise RuntimeError(n)
                count += n
    finally:
        lib.snd_pcm_close(pcm)


def relay(app, uid, gid):
    c = app / 'client'
    env = dict(HOME=str(c), XDG_RUNTIME_DIR=str(c), PULSE_SERVER='unix:'+str(c/'socket'),
               PATH='/usr/bin:/bin')
    source = sp.Popen([str(app/'usr/bin/parec'), '--device=tv.monitor', '--raw',
                       '--format=s16le', '--rate=48000', '--channels=2',
                       '--latency-msec=60'], cwd=c, env=env, user=uid, group=gid,
                      extra_groups=[], stdout=sp.PIPE, stderr=sp.DEVNULL)
    try:
        sink = sp.Popen([sys.executable,'-IB',__file__,'play'], stdin=source.stdout,
                        stderr=sp.DEVNULL)
    except Exception:
        source.kill()
        source.wait()
        raise
    finally:
        source.stdout.close()
    return source, sink


def stop(children):
    for p in children:
        if p.poll() is None:
            p.kill()
        p.wait(timeout=2)
    return ()


def serve(app, video):
    owner = (app/'client').stat()
    assert owner.st_uid != 0
    children = ()
    state = 'idle'
    last = 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with socket.socket(socket.AF_UNIX) as s:
        path = app/'toggle'
        s.bind(str(path))
        os.chmod(path, 0o600)
        os.chown(path, owner.st_uid, owner.st_gid)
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
                        conn.settimeout(0.1)
                        if struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1] != owner.st_uid:
                            continue
                        msg = conn.recv(16)
                        if msg == b'status':
                            last = time.monotonic()
                        elif msg == b'stop':
                            children = stop(children)
                            state = 'idle'
                        elif msg == b'start' and ok and not children and now-last < 2:
                            children = relay(app,owner.st_uid,owner.st_gid)
                            state = 'live'
                        conn.sendall(state.encode() if ok else b'blocked')
                except OSError:
                    continue
        finally:
            stop(children)


if __name__ == '__main__':
    if sys.argv[1:] == ['play']:
        stream()
    else:
        serve(Path(sys.argv[1]), Path(sys.argv[2]))

"""Bounded test. Only the local USB endpoint receives the desktop."""
import os
import pwd
import re
import signal
import struct
import subprocess
import threading
import time
from pathlib import Path
from queue import Queue, Full

from usb_write import writer as usb_writer


def heartbeats(fd, pending):
    """Forward every bulk byte to the session, whatever the read size.

    USB reads do not respect packet boundaries: a PING may arrive split
    or coalesced with the next packet, so nothing is filtered here --
    Stream.feed() reassembles. The thread runs until EOF/error; it does
    not die on a read counter or a full queue. PING-only chunks coalesce
    under pressure (liveness needs one), anything else backpressures
    rather than corrupting the framing by dropping bytes.
    """
    dropped = 0
    try:
        while True:
            data = os.read(fd, 4096)
            if not data:
                return
            try:
                pending.put_nowait(data)
            except Full:
                if len(data) % 4 == 0 and not any(data):
                    dropped += 1
                    if dropped % 100 == 1:
                        print('heartbeats coalesced', dropped, flush=True)
                    continue
                while True:
                    try:
                        pending.put(data, timeout=1)
                        break
                    except Full:
                        print('heartbeats backpressure', flush=True)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def read_frame_header(stream):
    """Exact 4-byte frame size from the capture pipe; EOF is IOError.

    A short read used to reach struct.unpack and surface as a bare
    struct.error, hiding that the capture process had died (M17).
    """
    header = stream.read(4)
    if len(header) != 4:
        raise IOError('capture pipe EOF')
    n, = struct.unpack('<I', header)
    if not 5 <= n <= 1048500:
        raise ValueError('bad size')
    return n


def capture_env(account, display, mode):
    # CANDW 19/12/2026: Xorg autenticado (-auth, sem -ac desde a
    # CANDV) recusou a captura sem cookie: "Authorization required"
    # apos handshake completo. Mesmo caminho de nura-shell/nura-wake.
    return dict(HOME=account.pw_dir, PATH='/usr/sbin:/usr/bin:/bin',
                DISPLAY=display, LD36_DISPLAY=display,
                XAUTHORITY=os.environ.get('XAUTHORITY',
                                          '/run/nura/xauthority'),
                GST_REGISTRY_UPDATE='no', GST_REGISTRY_FORK='no',
                LD36_SHM='1', LD36_STAR_FPS=str(mode.fps),
                LD36_STAR_BITRATE=str(mode.bitrate))


def send(session, tx, rx):
    angle = int(os.environ.get('LD36_ANGLE', '90'))
    if angle not in (0, 90, 180, 270):
        raise ValueError('angle')
    print('VDAT angle', angle, flush=True)
    mode = session.session.mode
    if (mode.width, mode.height) != (1280, 720):
        raise ValueError('resolution')
    account = pwd.getpwuid(int(os.environ['LD36_DESKTOP_UID']))
    if not account.pw_uid:
        raise ValueError('expected desktop account')
    # Sessao persistente (botao do desktop): sem teto de quadros nem
    # alarme total; quem encerra e o servico, via SIGTERM no pai.
    continuous = os.environ.get('LD36_CONTINUOUS') == '1'
    # Continuo: desarma qualquer alarme herdado do handshake; o
    # servico encerra via SIGTERM. Limitado: teto proprio de 46 s.
    signal.alarm(0 if continuous else 46)
    pending = Queue(8)
    threading.Thread(target=heartbeats, args=(os.dup(rx), pending), daemon=True).start()
    display = os.environ.get('LD36_DISPLAY', ':0')
    if not (display.startswith(':')
            and display[1:].replace('.', '', 1).isdigit()):
        raise ValueError('LD36_DISPLAY must be a local display like :0')
    env = capture_env(account, display, mode)
    if continuous:
        # Captura adaptativa em modo continuo (count=0 + LD36_CONTROL):
        # quadro estatico nao gasta encode, cadencia cai sob CPU/calor.
        env['LD36_CONTROL'] = '1'
        count, capture = 0, 'screen_adaptive.py'
    else:
        count, capture = 180, 'screen_source.py'
    with Path(__file__).with_name(capture).open('rb') as source:
        process = subprocess.Popen(['/usr/sbin/python3', '-IB', '-', str(count), 'pipe'],
                                   stdin=source, stdout=subprocess.PIPE, env=env, cwd='/',
                                   user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    try:
        start = time.monotonic()
        def drain_rx():
            while not pending.empty():
                session.feed(pending.get_nowait())
        import itertools
        for i in (itertools.count() if continuous else range(count)):
            n = read_frame_header(process.stdout)
            frame = process.stdout.read(n)
            if len(frame) != n:
                raise IOError('truncated')
            parts = re.split(b'\x00\x00\x00?\x01', frame)
            if parts[0] or not parts[1:] or not all(parts[1:]):
                raise ValueError('NAL framing')
            config, picture = [], []
            for nal in parts[1:]:
                target = config if nal[0] & 31 in (7, 8) else picture
                target.append(b'\0\0\0\1' + nal)
            # The offline adapter expires a session after 4 s without input.
            # Use confirmed incoming heartbeat traffic to track liveness.
            drain_rx()
            for batch in (config, picture):
                if batch:
                    session.video(b''.join(batch), int(time.time()*1000), angle)
                    # Capped chunks, per-frame deadline, heartbeat drain
                    # between chunks: a slow adapter cannot block the
                    # session tick past its 4 s liveness window (M14).
                    write = usb_writer(tx, deadline=time.monotonic() + 3,
                                       between=drain_rx)
                    while session.pending:
                        if not session.write_once(write):
                            raise IOError('bulk stalled')
            if i == 0 or i % 30 == 29:
                temperatures = [int(p.read_text()) for p in Path('/sys/class/thermal').glob('thermal_zone*/temp')]
                peak = max(temperatures)
                print('max sensor mC', peak, flush=True)
                if peak >= 65000:
                    raise RuntimeError('test temperature cutoff')
                print('screen frames', i + 1, 'elapsed', round(time.monotonic()-start, 2), flush=True)
        if process.wait(timeout=2):
            raise IOError('capture failed')
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                print('capture process did not die', flush=True)
        process.stdout.close()

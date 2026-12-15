"""NX591J: temporary AOA negotiation only. Run with independent rollback in RAM."""
import ctypes
import fcntl
import os
import signal
from pathlib import Path
import select
import subprocess
import sys
import time

from stream_ep0 import EVENT, SETUP, ControlLab, descriptors
from stream import Stream

root = Path('/sys/kernel/config/usb_gadget')
base = root / 'nura_usb/UDC'
g = root / 'ld36_trial'
udc = g / 'UDC'
cfg = g / 'configs/c.1'
fn = g / 'functions/ffs.ld36trial'
link = cfg / 'ffs.ld36trial'
mount = Path(__file__).resolve().parent / 'ffs'
controller = 'ci_hdrc.0'


def bound(p):
    return p.read_text().strip()


def restore():
    if udc.exists() and bound(udc) == controller:
        udc.write_text('\n')
    if not bound(base):
        base.write_text(controller)
    if bound(base) != controller:
        raise RuntimeError('base UDC')
    print('base restored', flush=True)


def cleanup():
    if link.is_symlink():
        link.unlink()
    if mount.is_mount():
        subprocess.run(['umount', str(mount)], check=True)
    for directory in (mount, fn, cfg, g):
        if directory.exists():
            directory.rmdir()


def build():
    for p in (g, cfg, fn, mount):
        p.mkdir()
    for key in ('idVendor', 'idProduct'):
        (g / key).write_text((base.parent / key).read_text())
    subprocess.run(['mount', '-t', 'functionfs', 'ld36trial', str(mount)], check=True)
    fd = os.open(mount / 'ep0', os.O_RDWR)
    for packet in (descriptors(), bytes.fromhex('02000000 10000000 00000000 00000000')):
        if os.write(fd, packet) != len(packet):
            raise IOError('descriptors')
    link.symlink_to(fn)
    return fd


def negotiate(fd):
    lab = ControlLab()
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if not select.select([fd], [], [], 0.5)[0]:
            continue
        event = os.read(fd, EVENT.size)
        raw, kind = EVENT.unpack(event)
        if kind != 4:
            print('event', kind, flush=True)
            continue
        direction, req, value, idx, size = SETUP.unpack(raw)
        print('request', req, idx, size, flush=True)
        if (direction, req, value) == (0x40, 52, 0) and idx <= 5 and 1 <= size <= 256:
            data = os.read(fd, size)
            if len(data) != size:
                raise IOError('short string')
            # Physical LD36 may omit the terminator. Keep the strict model
            # and all identity checks, normalizing only the local event.
            if b'\0' not in data and size < 256:
                print('unterminated', idx, flush=True)
                data += b'\0'
                event = EVENT.pack(SETUP.pack(direction, req, value, idx, size + 1), kind)
            lab.setup(event)
            lab.complete(data)
            print('accepted', req, flush=True)
            continue
        op, arg = lab.setup(event)
        if op == 'write':
            lab.complete(os.write(fd, arg))
        elif arg:
            lab.complete(os.read(fd, arg))
        else:
            # Python may optimize a zero-byte read away. EP0 needs the syscall.
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.read(fd, None, 0) != 0:
                raise OSError(ctypes.get_errno(), 'EP0 status')
            lab.complete(b'')
        print('accepted', req, flush=True)
        if req == 53:
            time.sleep(0.3)
            return lab
    raise TimeoutError('no START')


def mirror(lab, fd):
    udc.write_text('\n')
    (g / 'idVendor').write_text('0x18d1')
    (g / 'idProduct').write_text('0x2d00')
    time.sleep(0.6)
    udc.write_text(controller)
    end = time.monotonic() + 4
    while time.monotonic() < end:
        if not select.select([fd], [], [], 0.3)[0]:
            continue
        _, kind = EVENT.unpack(os.read(fd, EVENT.size))
        print('accessory event', kind, flush=True)
        if kind == 2:
            break
    else:
        raise TimeoutError('no accessory ENABLE')
    tx = os.open(mount / 'ep1', os.O_WRONLY)
    rx = os.open(mount / 'ep2', os.O_RDONLY)
    try:
        # FUNCTIONFS_ENDPOINT_DESC, packed usb_endpoint_descriptor.
        ep_in, ep_out = [fcntl.ioctl(p, 0x80096782, bytes(9))[2] for p in (tx, rx)]
        print('enabled', ep_in, ep_out, flush=True)
        session = Stream(lab.reenumerate(0x18d1, 0x2d00, configuration=1,
                                         bulk_in=ep_in, bulk_out=ep_out))
        def expired(*_):
            raise TimeoutError('bulk deadline')
        signal.signal(signal.SIGALRM, expired)
        signal.alarm(4)
        early_star = None
        for _ in range(24):
            chunk = os.read(rx, 4096)
            print('received', len(chunk), flush=True)
            if not chunk:
                break
            if (session.session.phase == 'sync' and not session.rx and len(chunk) == 25
                    and chunk[:8] == b'\x19\0\0\0CNYS'):
                version = int.from_bytes(chunk[16:18], 'little')
                print('SYNC version and meta length', version, chunk[24], flush=True)
                if version == 3 and chunk[24] == 0:
                    chunk = chunk[:16] + b'\x02\0' + chunk[18:]
            if len(chunk) >= 22 and chunk[4:8] == b'_PPA':
                print('APP message', chunk[20], chunk[21], flush=True)
                if (session.session.phase == 'ack' and not session.rx and len(chunk) == 32
                        and chunk[:8] == b'\x20\0\0\0_PPA'
                        and chunk[16:22] == bytes.fromhex('0c000000 0a01')):
                    # Respond to the peer's own sync using only local fields.
                    reply = bytearray(session.session._sync_control())
                    reply[21] = 0x81
                    if os.write(tx, reply) != len(reply):
                        raise IOError('short SYNC response')
                    print('peer sync answered', flush=True)
                    continue
            if (session.session.phase == 'ack' and session.rx == b'' and len(chunk) == 32
                    and chunk[:8] == b'\x20\0\0\0RRIM' and chunk[16:20] == b'RATS'
                    and early_star is None):
                print('STAR before ACK', flush=True)
                early_star = chunk
                continue
            if len(chunk) >= 16:
                print('channel', {b'RRIM':'mirror', b'_PPA':'app', b'CNYS':'sync'}.get(
                    chunk[4:8], 'other'), flush=True)
            session.feed(chunk)
            if early_star and session.session.phase == 'star':
                session.feed(early_star)
                early_star = None
            while session.pending:
                if not session.write_once(lambda data: os.write(tx, data)):
                    raise IOError('bulk stalled')
            print('phase', session.session.phase, flush=True)
            if session.session.mode:
                print('mode', session.session.mode, flush=True)
                if os.environ.get('LD36_SCREEN') == '1':
                    import screen_link
                    screen_link.send(session, tx, rx)
                elif os.environ.get('LD36_BARS') == '1':
                    import bars_trial
                    bars_trial.send(session, tx, rx)
                return
        raise IOError('no Mirror mode')
    finally:
        signal.alarm(0)
        os.close(rx)
        os.close(tx)


def run(live):
    if bound(base) != controller or g.exists() or mount.exists():
        raise RuntimeError('unexpected initial state')
    fd = None
    try:
        fd = build()
        print('ready', flush=True)
        if live:
            subprocess.run(['systemctl', 'is-active', '--quiet',
                            'nura-ep0-back' + os.environ['LD36_RUN'] + '.timer'], check=True)
            base.write_text('\n')
            time.sleep(0.45)
            udc.write_text(controller)
            mirror(negotiate(fd), fd)
    finally:
        restore()
        if fd is not None:
            os.close(fd)
        cleanup()


if __name__ == '__main__':
    mode, = sys.argv[1:]
    if mode == 'restore':
        restore()
    elif mode in ('dry', 'live'):
        run(mode == 'live')
    else:
        raise SystemExit('dry | live | restore')

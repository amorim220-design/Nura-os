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
from mirror import MAX_PACKET
import auth as ld36_auth
from usb_write import writer as usb_writer, write_all as usb_write_all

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


def _read_exact(fd, size, deadline):
    """Read exactly size bytes from a nonblocking fd before deadline."""
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('EP0 read deadline')
        if not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError('EP0 read deadline')
        try:
            chunk = os.read(fd, size - len(data))
        except (BlockingIOError, InterruptedError):
            continue
        if not chunk:
            raise IOError('EP0 short read')
        data += chunk
    return bytes(data)


def _write_exact(fd, data, deadline):
    """Write all of data to a nonblocking fd before deadline.

    Each os.write keeps the caller's chunking: bulk writes stay capped by
    the caller (4096 bytes on FunctionFS), descriptors go in one packet.
    """
    view = memoryview(data)
    while view:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('EP0 write deadline')
        # Escrever primeiro: o ep0 do FunctionFS aceita descritores/
        # strings antes do bind, mas o poll dele nao sinaliza POLLOUT
        # nesse estado -- esperar writable antes do write trava ate o
        # deadline sem nunca tentar (visto no NX591J, CANDN). So no
        # EAGAIN esperamos, e com teto curto para retentar o write.
        try:
            n = os.write(fd, view)
        except InterruptedError:
            continue
        except BlockingIOError:
            select.select([], [fd], [], min(remaining, 0.05))
            continue
        if n <= 0:
            raise IOError('EP0 short write')
        view = view[n:]
    return len(data)


def _status_stage(fd, deadline):
    """Complete an EP0 status stage with a zero-byte read, with deadline."""
    libc = ctypes.CDLL(None, use_errno=True)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('EP0 status deadline')
        ready = select.select([fd], [fd], [], remaining)
        if not (ready[0] or ready[1]):
            raise TimeoutError('EP0 status deadline')
        # Python may optimize a zero-byte read away. EP0 needs the syscall.
        if libc.read(fd, None, 0) == 0:
            return
        err = ctypes.get_errno()
        if err not in (11, 4):  # EAGAIN, EINTR: retry until deadline
            raise OSError(err, 'EP0 status')


def _restore_udc():
    """Unbind the trial gadget and rebind the base UDC. Idempotent."""
    errors = []
    try:
        if udc.exists() and bound(udc) == controller:
            udc.write_text('\n')
    except OSError as e:
        errors.append(e)
    try:
        if base.exists() and not bound(base):
            base.write_text(controller)
        if not base.exists() or bound(base) != controller:
            raise RuntimeError('base UDC')
    except (OSError, RuntimeError) as e:
        errors.append(e)
    if errors:
        raise RuntimeError('restore UDC: %r' % (errors,))
    print('base restored', flush=True)


def restore():
    """Full restore: base UDC back and trial gadget/mount removed.

    Every step is attempted even if another fails, so a stuck adapter or
    a busy mount never leaves the gadget bound without a way back.
    """
    errors = []
    for step in (_restore_udc, cleanup):
        try:
            step()
        except Exception as e:  # keep restoring the remaining resources
            errors.append(e)
    if errors:
        raise RuntimeError('restore incomplete: %r' % (errors,))


def cleanup():
    """Remove link, mount and gadget dirs; each step independent."""
    errors = []
    def attempt(fn):
        try:
            fn()
        except (OSError, subprocess.SubprocessError) as e:
            errors.append(e)
    if link.is_symlink():
        attempt(link.unlink)
    if mount.is_mount():
        attempt(lambda: subprocess.run(['umount', str(mount)], check=True,
                                       timeout=10))
    for directory in (mount, fn, cfg, g):
        if directory.exists():
            attempt(directory.rmdir)
    if errors:
        raise RuntimeError('cleanup incomplete: %r' % (errors,))


def build():
    created = []
    fd = None
    mounted = False
    try:
        for p in (g, cfg, fn, mount):
            p.mkdir()
            created.append(p)
        for key in ('idVendor', 'idProduct'):
            (g / key).write_text((base.parent / key).read_text())
        subprocess.run(['mount', '-t', 'functionfs', 'ld36trial', str(mount)],
                       check=True, timeout=10)
        mounted = True
        fd = os.open(mount / 'ep0', os.O_RDWR | os.O_NONBLOCK)
        # Ordem do FunctionFS: descritores e strings no ep0 antes de
        # ligar a funcao na configuracao e de bind no UDC (run()).
        # Deadline por pacote e log de progresso: se o ep0 travar no
        # aparelho, o log diz em qual pacote parou.
        for name, packet in (('descriptors', descriptors()),
                             ('strings', bytes.fromhex(
                                 '02000000 10000000 00000000 00000000'))):
            _write_exact(fd, packet, time.monotonic() + 5)
            print('ep0', name, 'ok', flush=True)
        link.symlink_to(fn)
        return fd
    except BaseException:
        # Roll back whatever was created; never leak the EP0 fd or a mount.
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            if link.is_symlink():
                link.unlink()
        except OSError:
            pass
        if mounted:
            try:
                subprocess.run(['umount', str(mount)], check=False, timeout=10)
            except (OSError, subprocess.SubprocessError):
                pass
        for directory in reversed(created):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise


def negotiate(fd):
    lab = ControlLab()
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if not select.select([fd], [], [], 0.5)[0]:
            continue
        event = _read_exact(fd, EVENT.size, end)
        raw, kind = EVENT.unpack(event)
        if kind != 4:
            print('event', kind, flush=True)
            continue
        direction, req, value, idx, size = SETUP.unpack(raw)
        print('request', req, idx, size, flush=True)
        if (direction, req, value) == (0x40, 52, 0) and idx <= 5 and 1 <= size <= 256:
            data = _read_exact(fd, size, end)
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
            _write_exact(fd, arg, end)
            lab.complete(len(arg))
        elif arg:
            lab.complete(_read_exact(fd, arg, end))
        else:
            _status_stage(fd, end)
            lab.complete(b'')
        print('accepted', req, flush=True)
        if req == 53:
            time.sleep(0.3)
            return lab
    raise TimeoutError('no START')


class _Handshake:
    """Frame bulk bytes into packets, whatever the USB read boundaries.

    The physical adapter may fragment or coalesce SYNC/_PPA/STAR, so the
    deviations below run per framed packet, never per os.read chunk.
    Everything else goes to Stream.feed(), which already reassembles.
    """
    def __init__(self, session):
        self.session = session
        self.buf = bytearray()
        self.early_star = None

    def feed(self, chunk, answer):
        self.buf += chunk
        while len(self.buf) >= 4:
            n = int.from_bytes(self.buf[:4], 'little')
            if n and not 16 <= n <= MAX_PACKET:
                raise IOError('bad packet length')
            size = n or 4  # PING
            if len(self.buf) < size:
                break
            packet = bytes(self.buf[:size])
            del self.buf[:size]
            self._packet(packet, answer)

    def _packet(self, packet, answer):
        session = self.session
        phase = session.session.phase
        if phase == 'sync' and len(packet) == 25 and packet[:8] == b'\x19\0\0\0CNYS':
            version = int.from_bytes(packet[16:18], 'little')
            print('SYNC version and meta length', version, packet[24], flush=True)
            if version == 3 and packet[24] == 0:
                packet = packet[:16] + b'\x02\0' + packet[18:]
        if len(packet) >= 22 and packet[4:8] == b'_PPA':
            print('APP message', packet[20], packet[21], flush=True)
            if (phase == 'ack' and len(packet) == 32
                    and packet[:8] == b'\x20\0\0\0_PPA'
                    and packet[16:22] == bytes.fromhex('0c000000 0a01')):
                # Respond to the peer's own sync using only local fields.
                reply = bytearray(session.session._sync_control())
                reply[21] = 0x81
                answer(bytes(reply))
                print('peer sync answered', flush=True)
                return
        if (phase == 'ack' and len(packet) == 32
                and packet[:8] == b'\x20\0\0\0RRIM' and packet[16:20] == b'RATS'
                and self.early_star is None):
            print('STAR before ACK', flush=True)
            self.early_star = packet
            return
        if len(packet) >= 16:
            print('channel', {b'RRIM': 'mirror', b'_PPA': 'app', b'CNYS': 'sync'}.get(
                packet[4:8], 'other'), flush=True)
        session.feed(packet)
        if self.early_star and session.session.phase == 'star':
            session.feed(self.early_star)
            self.early_star = None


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
        _, kind = EVENT.unpack(_read_exact(fd, EVENT.size, end))
        print('accessory event', kind, flush=True)
        if kind == 2:
            break
    else:
        raise TimeoutError('no accessory ENABLE')
    tx = os.open(mount / 'ep1', os.O_WRONLY)
    try:
        rx = os.open(mount / 'ep2', os.O_RDONLY)
    except BaseException:
        os.close(tx)
        raise
    try:
        # FUNCTIONFS_ENDPOINT_DESC, packed usb_endpoint_descriptor.
        ep_in, ep_out = [fcntl.ioctl(p, 0x80096782, bytes(9))[2] for p in (tx, rx)]
        print('enabled', ep_in, ep_out, flush=True)
        # A7 policy: required enforces the paired receiver, compat is
        # the explicit legacy flow with a warning, off is lab-only.
        mode, authenticator, warning = ld36_auth.policy()
        print('LD36_AUTH', mode, flush=True)
        if warning:
            print('AVISO', warning, flush=True)
        session = Stream(lab.reenumerate(0x18d1, 0x2d00, configuration=1,
                                         bulk_in=ep_in, bulk_out=ep_out),
                         authenticator=authenticator)
        def expired(*_):
            raise TimeoutError('bulk deadline')
        signal.signal(signal.SIGALRM, expired)
        signal.alarm(4)
        handshake = _Handshake(session)
        while True:
            chunk = os.read(rx, 4096)
            print('received', len(chunk), flush=True)
            if not chunk:
                break
            signal.alarm(4)  # inactivity deadline, not a total budget
            handshake.feed(chunk, lambda reply: usb_write_all(
                tx, reply, deadline=time.monotonic() + 4))
            write = usb_writer(tx, deadline=time.monotonic() + 4)
            while session.pending:
                if not session.write_once(write):
                    raise IOError('bulk stalled')
            print('phase', session.session.phase, flush=True)
            if session.session.mode:
                print('mode', session.session.mode, flush=True)
                # Handshake concluido: o alarme de inatividade de 4 s
                # nao pode matar o streaming saudavel (imagem apareceu
                # por segundos e caiu com bulk deadline). Quem
                # supervisiona o continuo e o servico/SIGTERM; o
                # ensaio limitado arma o proprio teto (46 s screen,
                # 4 s bars) dentro do send.
                signal.alarm(0)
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
        for p in (rx, tx):
            try:
                os.close(p)
            except OSError:
                pass


class _Terminated(Exception):
    pass


def run(live):
    if bound(base) != controller or g.exists() or mount.exists():
        raise RuntimeError('unexpected initial state')
    def terminate(*_):
        raise _Terminated('SIGTERM')
    previous = signal.signal(signal.SIGTERM, terminate)
    fd = None
    try:
        fd = build()
        print('ready', flush=True)
        if live:
            if os.environ.get('LD36_NO_TIMER') != '1':
                # Ensaio de laboratorio: exige temporizador externo de
                # restauracao. No servico persistente (LD36_NO_TIMER=1)
                # quem supervisiona e o ld36_service + systemd, e o
                # finally abaixo restaura o gadget em qualquer saida.
                # So a exigencia do timer e condicional: o bind do UDC
                # e a negociacao acontecem nos dois modos.
                subprocess.run(['systemctl', 'is-active', '--quiet',
                                'nura-ep0-back' + os.environ['LD36_RUN'] + '.timer'],
                               check=True, timeout=5)
            base.write_text('\n')
            time.sleep(0.45)
            udc.write_text(controller)
            mirror(negotiate(fd), fd)
    finally:
        # Each step runs even if another fails: a stuck restore must not
        # skip closing EP0 or removing the gadget, and vice versa.
        errors = []
        steps = [_restore_udc]
        if fd is not None:
            steps.append(lambda: os.close(fd))
        steps.append(cleanup)
        for step in steps:
            try:
                step()
            except Exception as e:
                errors.append(e)
        signal.signal(signal.SIGTERM, previous)
        if errors:
            print('teardown errors', errors, flush=True)


if __name__ == '__main__':
    mode, = sys.argv[1:]
    if mode == 'restore':
        restore()
    elif mode in ('dry', 'live'):
        run(mode == 'live')
    else:
        raise SystemExit('dry | live | restore')

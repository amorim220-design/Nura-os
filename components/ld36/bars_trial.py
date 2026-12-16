"""Short, synthetic VDAT test. No X11 capture or microphone access."""
from hashlib import sha256
import os
from pathlib import Path
import re
import signal
import threading
import time

from usb_write import writer as usb_writer


def payloads():
    raw = Path(__file__).with_name('bars.h264').read_bytes()
    if sha256(raw).hexdigest() != 'b2b1a9a03eed9c0bb77232e3878bae0607d1008516d3043bcce51bf14c21a634':
        raise ValueError('unverified test pattern')
    parts = re.split(b'\x00\x00\x00?\x01', raw)
    if parts[0] or [n[0] & 31 for n in parts[1:]] != [7, 8, 6, 5] + [1] * 9:
        raise ValueError('unexpected test bitstream')
    units = [b'\0\0\0\1' + n for n in parts[1:]]
    return units[0] + units[1], [units[2] + units[3]] + units[4:]


def drain(fd):
    # Bounded test only. Drain incoming control traffic without executing commands.
    try:
        # Until EOF: the old 128-read cap let the RX endpoint fill and
        # stall the adapter mid-test (M14).
        i = 0
        while True:
            block = os.read(fd, 4096)
            if not block:
                break
            if i < 5:
                print('RX bytes', len(block), flush=True)
            i += 1
    except OSError:
        pass
    finally:
        os.close(fd)


def send(session, tx, rx):
    mode = session.session.mode
    if (mode.width, mode.height) != (1280, 720):
        raise ValueError('unexpected resolution')
    config, frames = payloads()
    threading.Thread(target=drain, args=(os.dup(rx),), daemon=True).start()
    signal.alarm(4)
    def emit(buf):
        session.video(buf, int(time.time() * 1000))
        write = usb_writer(tx, deadline=time.monotonic() + 2)
        while session.pending:
            if not session.write_once(write):
                raise IOError('VDAT blocked')
    emit(config)
    print('config written', flush=True)
    start = time.monotonic()
    for i in range(30):
        time.sleep(max(0, start + i / 10 - time.monotonic()))
        emit(frames[i % 10])
        if i < 3 or i % 5 == 4:
            print('frames written', i + 1, flush=True)
    print('VDAT config + 30 frames written', flush=True)

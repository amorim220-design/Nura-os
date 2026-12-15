"""Isolated ALSA output proof. No recording, USB or global configuration."""
import ctypes as c
import os
import struct
import math
import signal


def verify():
    signal.alarm(6)
    rd, wr = os.pipe()
    cfg = os.memfd_create("ld36-pcm")
    config = ('pcm.discard { type null }\n'
              'pcm.tv { type file slave.pcm "discard" file %d format "raw" }\n' % wr)
    os.write(cfg, config.encode())
    os.lseek(cfg, 0, 0)
    os.environ['ALSA_CONFIG_PATH'] = '/proc/self/fd/%d' % cfg
    lib = c.CDLL('libasound.so.2')
    ptr, integer = c.c_void_p, c.c_int

    def call(name, args, *values, ret=integer):
        f = getattr(lib, 'snd_pcm_' + name)
        f.argtypes, f.restype = args, ret
        result = f(*values)
        if result < 0:
            raise RuntimeError(name, result)
        return result

    handle = ptr()
    call('open', [ptr, c.c_char_p, integer, integer], c.byref(handle), b'tv', 0, 0)
    try:
        fmt = call('format_value', [c.c_char_p], b'S16_LE')
        call('set_params', [ptr] + [integer]*6, handle, fmt, 3, 2, 48000, 0, 20000)
        data = b''.join(struct.pack('<hh', v, -v) for v in
                        (round(500*math.sin(i*math.pi/24)) for i in range(480)))
        if call('writei', [ptr, c.c_char_p, c.c_ulong], handle, data, 480,
                ret=c.c_long) != 480:
            raise IOError('short write')
        call('drain', [ptr], handle)
    finally:
        call('close', [ptr], handle)
    os.set_blocking(rd, False)
    if os.read(rd, 4096) != data:
        raise IOError('PCM mismatch')
    print('ALSA S16_LE stereo 48000 Hz, 480 frames, 1920 bytes verified')


if __name__ == '__main__':
    verify()

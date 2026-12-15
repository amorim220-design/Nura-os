"""Local X11 capture. Pipe-only continuous mode, always unprivileged."""
import itertools
import ctypes as c
import os
import struct
import sys
import time
import re
import resource

P, I, L, S = c.c_void_p, c.c_int, c.c_ulong, c.c_char_p


def bind(lib, name, ret, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = ret, args
    return f


class Image(c.Structure):
    _fields_ = [(n, I) for n in ('width', 'height', 'offset', 'fmt')] + [
        ('data', P)] + [(n, I) for n in ('order', 'unit', 'bits', 'pad',
                                         'depth', 'stride', 'bpp')] + [
        ('red', L), ('green', L), ('blue', L)]


class Segment(c.Structure):
    _fields_ = [('xid', L), ('sid', I), ('addr', P), ('readonly', I)]


class SharedCapture:
    """One private, auto-removed SysV segment shared with the local X server."""
    def __init__(self, x, d, screen, w, h):
        ext = c.CDLL('libXext.so.6')
        libc = c.CDLL(None)
        if not bind(ext, 'XShmQueryExtension', I, P)(d):
            raise RuntimeError('no MIT-SHM')
        visual = bind(x, 'XDefaultVisual', P, P, I)(d, screen)
        depth = bind(x, 'XDefaultDepth', I, P, I)(d, screen)
        self.seg = Segment()
        self.im = bind(ext, 'XShmCreateImage', c.POINTER(Image), P, P, I, I, P, P, I, I)(
            d, visual, depth, 2, None, c.byref(self.seg), w, h)
        if not self.im or not w*4 <= self.im.contents.stride <= w*8:
            raise RuntimeError('shared image layout')
        sid = bind(libc, 'shmget', I, I, L, I)(0, self.im.contents.stride*h, 0o1600)
        if sid < 0:
            raise RuntimeError('no shared memory')
        self.seg.sid = sid
        self.seg.addr = bind(libc, 'shmat', P, I, P, I)(sid, None, 0)
        # Linux permits Xorg to attach after IPC_RMID while this process is attached.
        if bind(libc, 'shmctl', I, I, I, P)(sid, 0, None) or self.seg.addr == P(-1).value:
            raise RuntimeError('shared memory attach')
        self.im.contents.data = self.seg.addr
        if not bind(ext, 'XShmAttach', I, P, P)(d, c.byref(self.seg)):
            raise RuntimeError('XShmAttach')
        bind(x, 'XSync', I, P, I)(d, 0)
        self.read = bind(ext, 'XShmGetImage', I, P, L, P, I, I, L)
        self.detach = bind(ext, 'XShmDetach', I, P, P)
        self.unmap = bind(libc, 'shmdt', I, P)

    def close(self, d):
        self.detach(d, c.byref(self.seg))
        self.unmap(self.seg.addr)


class Cadence:
    """Two consecutive busy samples slow capture, three quiet samples restore it."""
    def __init__(self):
        self.fps = 6
        self.next_sample = 0
        self.last = None
        self.hot = self.cool = 0

    def update(self, values):
        prev, self.last = self.last, values
        if not prev:
            return
        total, idle = (x-y for x,y in zip(values,prev))
        if not 0 <= idle <= total or total == 0:
            self.hot = self.cool = 0
            return
        busy = 1 - idle/total
        self.hot = self.hot + 1 if busy >= .90 else 0
        self.cool = self.cool + 1 if busy <= .78 else 0
        if self.hot >= 2:
            self.fps = 4
        elif self.cool >= 3:
            self.fps = 6

    def interval(self, now):
        if now >= self.next_sample:
            self.next_sample = now + 2
            try:
                with open('/proc/stat') as f:
                    t = list(map(int, f.readline().split()[1:9]))
                self.update((sum(t), t[3]+t[4]))
            except (OSError, ValueError, IndexError):
                self.last = None
                self.hot = self.cool = 0
                self.fps = 6
        return 1/self.fps


def run(count, pipe):
    continuous = count == 0 and pipe and os.environ.get('LD36_CONTROL') == '1'
    if os.geteuid() == 0 or not (continuous or 1 <= count <= 360):
        raise RuntimeError('invalid capture mode')
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.nice(8)
    x = c.CDLL('libX11.so.6')
    scale = bind(c.CDLL('libyuv.so'), 'ARGBScale', I, P, I, I, I, P, I, I, I, I)
    convert = bind(c.CDLL('libyuv.so'), 'ARGBToI420', I, P, I, P, I, P, I, P, I, I, I)
    d = bind(x, 'XOpenDisplay', P, S)(b':0')
    if not d:
        raise RuntimeError('no display')
    root = bind(x, 'XDefaultRootWindow', L, P)(d)
    screen = bind(x, 'XDefaultScreen', I, P)(d)
    w, h = [bind(x, 'XDisplay' + n, I, P, I)(d, screen) for n in ('Width', 'Height')]
    if (w, h) != (1920, 1080):
        raise RuntimeError('unexpected dimensions')
    get = bind(x, 'XGetImage', c.POINTER(Image), P, L, I, I, I, I, L, I)
    destroy = bind(x, 'XDestroyImage', I, P)
    g = c.CDLL('libgstreamer-1.0.so.0')
    a = c.CDLL('libgstapp-1.0.so.0')
    bind(g, 'gst_init', None, P, P)(None, None)
    error = P()
    # Full resolution is for local measurements until the peer requests it.
    native = not pipe and os.environ.get('LD36_NATIVE') == '1'
    ow, oh = (w, h) if native else (1280, 720)
    graph = ('appsrc name=src is-live=true format=time do-timestamp=true '
             f'caps=video/x-raw,format=I420,width={ow},height={oh},framerate=6/1 '
             '! openh264enc complexity=low multi-thread=1 bitrate=6000000 qp-max=22 gop-size=18 '
             '! appsink name=sink sync=false max-buffers=2').encode('ascii')
    pipeline = bind(g, 'gst_parse_launch', P, S, P)(graph, c.byref(error))
    if not pipeline or error.value:
        raise RuntimeError('pipeline creation failed')
    find = bind(g, 'gst_bin_get_by_name', P, P, S)
    src, sink = find(pipeline, b'src'), find(pipeline, b'sink')
    state = bind(g, 'gst_element_set_state', I, P, I)
    alloc = bind(g, 'gst_buffer_new_allocate', P, P, L, P)
    fill = bind(g, 'gst_buffer_fill', L, P, L, P, L)
    push = bind(a, 'gst_app_src_push_buffer', I, P, P)
    pull = bind(a, 'gst_app_sink_try_pull_sample', P, P, L)
    extract = bind(g, 'gst_buffer_extract', L, P, L, P, L)
    size = bind(g, 'gst_buffer_get_size', L, P)
    buffer = bind(g, 'gst_sample_get_buffer', P, P)
    release = bind(g, 'gst_sample_unref', None, P)
    if not src or not sink or not state(pipeline, 4):
        raise RuntimeError('pipeline start')
    plane = ow * oh
    rgb = None if native else c.create_string_buffer(plane * 4)
    pixels = c.create_string_buffer(plane * 3 // 2)
    addr = c.addressof(pixels)
    shared = SharedCapture(x, d, screen, w, h) if os.getenv('LD36_SHM') == '1' else None
    start, cpu = time.monotonic(), time.process_time()
    total = 0
    samples = [0., 0., 0.]
    try:
        cadence = Cadence()
        next_frame = start
        for i in (itertools.count() if continuous else range(count)):
            time.sleep(max(0, next_frame - time.monotonic()))
            now = time.monotonic()
            next_frame = now + (cadence.interval(now) if continuous else 1/6)
            t0 = time.monotonic()
            if shared:
                im = shared.im
                if not shared.read(d, root, im, 0, 0, -1):
                    raise RuntimeError('shared capture failed')
            else:
                im = get(d, root, 0, 0, w, h, -1, 2)
            t1 = time.monotonic()
            if not im:
                raise RuntimeError('capture failed')
            try:
                m = im.contents
                if (m.width, m.height, m.bpp, m.order, m.red, m.green, m.blue) != (
                        w, h, 32, 0, 0xff0000, 0xff00, 0xff) or m.stride < w * 4:
                    raise RuntimeError('pixel format')
                rgb_ptr, stride = m.data, m.stride
                if not native:
                    # Bilinear filtering instead of dropping every third source pixel.
                    if scale(rgb_ptr, stride, w, h, rgb, ow*4, ow, oh, 2):
                        raise RuntimeError('scaling failed')
                    rgb_ptr, stride = rgb, ow*4
                if convert(rgb_ptr, stride, addr, ow, addr + plane, ow//2,
                           addr + plane * 5 // 4, ow//2, ow, oh):
                    raise RuntimeError('conversion failed')
            finally:
                if not shared:
                    destroy(im)
            t2 = time.monotonic()
            b = alloc(None, len(pixels), None)
            if not b or fill(b, 0, pixels, len(pixels)) != len(pixels) or push(src, b):
                raise RuntimeError('push failed')
            sample = pull(sink, 2000000000)
            for j, delta in enumerate((t1-t0, t2-t1, time.monotonic()-t2)):
                samples[j] += delta
            if not sample:
                raise RuntimeError('encoder timeout')
            try:
                encoded = buffer(sample)
                n = size(encoded)
                if not 5 <= n <= 1048500:
                    raise RuntimeError('frame size')
                data = c.create_string_buffer(n)
                if extract(encoded, 0, data, n) != n:
                    raise RuntimeError('short frame')
                units = re.split(b'\x00\x00\x00?\x01', data.raw)
                types = [u[0] & 31 for u in units[1:]]
                if units[0] or not types or (i == 0 and not {7, 8, 5}.issubset(types)):
                    raise RuntimeError('no initial keyframe')
                total += n
                if pipe:
                    sys.stdout.buffer.write(struct.pack('<I', n) + data.raw)
                    sys.stdout.buffer.flush()
            finally:
                release(sample)
    finally:
        state(pipeline, 1)
        if shared:
            shared.close(d)
            destroy(shared.im)
        bind(x, 'XCloseDisplay', I, P)(d)
    print('capture/scale/encode ms', [round(t*1000/count, 1) for t in samples], file=sys.stderr)
    print('frames', count, 'bytes', total, 'elapsed', round(time.monotonic()-start, 2),
          'cpu_seconds', round(time.process_time()-cpu, 2), file=sys.stderr)


if __name__ == '__main__':
    run(int(sys.argv[1]), sys.argv[2] == 'pipe')

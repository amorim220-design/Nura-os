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
    """One private, auto-removed SysV segment shared with the local X server.

    Construction rolls back in reverse order on any failure and
    close() is idempotent and partial-safe: the old code leaked the
    image/segment/attachment when a middle step failed and a second
    close() detached/unmapped again (M17).
    """
    def __init__(self, x, d, screen, w, h):
        self.im = None
        self.seg = Segment()
        self.read = self.detach = self.unmap = self.destroy = None
        self._shmctl = None
        self._sid = None
        self._attached = self._mapped = self._removed = False
        try:
            ext = c.CDLL('libXext.so.6')
            libc = c.CDLL(None)
            if not bind(ext, 'XShmQueryExtension', I, P)(d):
                raise RuntimeError('no MIT-SHM')
            visual = bind(x, 'XDefaultVisual', P, P, I)(d, screen)
            depth = bind(x, 'XDefaultDepth', I, P, I)(d, screen)
            self.destroy = bind(x, 'XDestroyImage', I, P)
            self.detach = bind(ext, 'XShmDetach', I, P, P)
            self.unmap = bind(libc, 'shmdt', I, P)
            self._shmctl = bind(libc, 'shmctl', I, I, I, P)
            self.im = bind(ext, 'XShmCreateImage', c.POINTER(Image),
                           P, P, I, I, P, P, I, I)(
                d, visual, depth, 2, None, c.byref(self.seg), w, h)
            if not self.im or not w*4 <= self.im.contents.stride <= w*8:
                raise RuntimeError('shared image layout')
            sid = bind(libc, 'shmget', I, I, L, I)(
                0, self.im.contents.stride*h, 0o1600)
            if sid < 0:
                raise RuntimeError('no shared memory')
            self._sid = self.seg.sid = sid
            self.seg.addr = bind(libc, 'shmat', P, I, P, I)(sid, None, 0)
            self._mapped = self.seg.addr not in (None, P(-1).value)
            # Linux permits Xorg to attach after IPC_RMID while this
            # process is attached.
            if self._shmctl(sid, 0, None) == 0:
                self._removed = True
            if not self._mapped or not self._removed:
                raise RuntimeError('shared memory attach')
            self.im.contents.data = self.seg.addr
            if not bind(ext, 'XShmAttach', I, P, P)(d, c.byref(self.seg)):
                raise RuntimeError('XShmAttach')
            self._attached = True
            bind(x, 'XSync', I, P, I)(d, 0)
            self.read = bind(ext, 'XShmGetImage', I, P, L, P, I, I, L)
        except BaseException:
            self.close(d)
            raise

    def close(self, d):
        if self._attached:
            self._attached = False
            if self.detach:
                self.detach(d, c.byref(self.seg))
        if self._mapped:
            self._mapped = False
            if self.unmap:
                self.unmap(self.seg.addr)
            self.seg.addr = None
        if self._sid is not None and not self._removed:
            self._removed = True
            if self._shmctl:
                self._shmctl(self._sid, 0, None)  # IPC_RMID
        if self.im:
            im, self.im = self.im, None
            if self.destroy:
                self.destroy(im)


def nal_types(data):
    """Annex-B NAL types; empty/trailing units are framing errors.

    Indexing an empty unit used to raise a bare IndexError (M17).
    """
    units = re.split(b'\x00\x00\x00?\x01', data)
    if units[0] or len(units) < 2 or not all(units[1:]):
        raise RuntimeError('NAL framing')
    return [unit[0] & 31 for unit in units[1:]]


class _GError(c.Structure):
    _fields_ = [('domain', c.c_uint32), ('code', I), ('message', S)]


def _gst_error_text(glib, error_ptr):
    """Copy a GError message out and free the GError (M17)."""
    if not error_ptr:
        return ''
    err = c.cast(error_ptr, c.POINTER(_GError)).contents
    text = err.message.decode('utf-8', 'replace') if err.message else ''
    bind(glib, 'g_error_free', None, P)(error_ptr)
    return text


def _drain_bus(g, glib, bus):
    """Pop pending GStreamer ERROR messages; return the first text.

    Bus errors were never read, so encoder failures surfaced only as
    an unexplained pull timeout; messages are unreffed here (M17).
    """
    if not bus:
        return None
    pop = bind(g, 'gst_bus_pop_filtered', P, P, I)
    parse = bind(g, 'gst_message_parse_error', None, P, P, P)
    unref = bind(g, 'gst_mini_object_unref', None, P)
    found = None
    while True:
        msg = pop(bus, 2)  # GST_MESSAGE_ERROR
        if not msg:
            return found
        try:
            err, debug = P(), P()
            parse(msg, c.byref(err), c.byref(debug))
            text = _gst_error_text(glib, err.value)
            if debug.value:
                bind(glib, 'g_free', None, P)(debug.value)
            if found is None and text:
                found = text
        finally:
            unref(msg)


def _teardown_gst(g, pipeline, src, sink, bus):
    """NULL the pipeline and drop every owned reference (M17).

    gst_bin_get_by_name/gst_element_get_bus return new references;
    none of src/sink/bus/pipeline was ever unreffed.
    """
    if pipeline:
        bind(g, 'gst_element_set_state', I, P, I)(pipeline, 1)  # NULL
    unref = bind(g, 'gst_object_unref', None, P)
    for obj in (src, sink, bus, pipeline):
        if obj:
            unref(obj)

def star_caps(env):
    """STAR profile ceilings from the caller; never raise local limits."""
    def cap(name, local):
        try:
            value = int(env.get(name, ''))
        except ValueError:
            return local
        return min(local, value) if value > 0 else local
    return cap('LD36_STAR_FPS', 6), cap('LD36_STAR_BITRATE', 6_000_000)


def _peak_temp_mc():
    try:
        import glob
        values = []
        for path in glob.glob('/sys/class/thermal/thermal_zone*/temp'):
            with open(path) as f:
                values.append(int(f.read()))
        return max(values) if values else None
    except (OSError, ValueError):
        return None


class Cadence:
    """Step capture 6->4->2 fps under CPU load, cap by temperature.

    Two consecutive busy samples step down one level; three quiet
    samples step back up. Temperature caps fps continuously with 3 C
    hysteresis (>=55 C: 4, >=60 C: 2, >=65 C: 1) instead of a single
    cutoff. A /proc/stat read error keeps the current rate: failing
    open to full speed is what saturated the CPU in the first place.
    """
    STEPS = (6, 4, 2)

    def __init__(self, max_fps=6, temp_reader=_peak_temp_mc):
        self.max_fps = max(1, min(6, max_fps))
        self.temp_reader = temp_reader
        self.level = 0
        self.thermal_cap = self.max_fps
        self.next_sample = 0
        self.last = None
        self.hot = self.cool = 0

    @property
    def fps(self):
        return min(self.STEPS[self.level], self.max_fps, self.thermal_cap)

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
        if self.hot >= 2 and self.level < len(self.STEPS) - 1:
            self.level += 1
            self.hot = 0
        elif self.cool >= 3 and self.level > 0:
            self.level -= 1
            self.cool = 0

    def _thermal(self):
        peak = self.temp_reader() if self.temp_reader else None
        if peak is None:
            return
        # Hysteresis: a cap engages at its limit and only releases
        # 3 C below it, so the rate does not flap around a threshold.
        if peak >= 65000 or (self.thermal_cap <= 1 and peak >= 62000):
            self.thermal_cap = 1
        elif peak >= 60000 or (self.thermal_cap <= 2 and peak >= 57000):
            self.thermal_cap = 2
        elif peak >= 55000 or (self.thermal_cap <= 4 and peak >= 52000):
            self.thermal_cap = 4
        else:
            self.thermal_cap = self.max_fps

    def interval(self, now):
        if now >= self.next_sample:
            self.next_sample = now + 2
            self._thermal()
            try:
                with open('/proc/stat') as f:
                    t = list(map(int, f.readline().split()[1:9]))
                self.update((sum(t), t[3]+t[4]))
            except (OSError, ValueError, IndexError):
                self.last = None
                self.hot = self.cool = 0
        return 1/self.fps


def fingerprint(data, stride=None, rows=32):
    """Cheap sampled hash of a frame: 32 rows x 8 chunks, no full scan.

    Accepts bytes/memoryview of the whole frame. Sampling can miss a
    tiny change between sample points; FrameGate's periodic refresh
    bounds how long such a change stays off the TV.
    """
    view = memoryview(data)
    if stride is None:
        stride = len(view)
    height = len(view) // stride if stride else 0
    if not height:
        return hash(bytes(view))
    chunks = []
    for r in range(rows):
        base = (height * r // rows) * stride
        for k in range(8):
            start = base + stride * k // 8
            chunks.append(bytes(view[start:start + 64]))
    return hash(b''.join(chunks))


def fingerprint_at(addr, stride, height, rows=32):
    """Same sampling as fingerprint(), reading only chunks via ctypes."""
    chunks = []
    for r in range(rows):
        base = addr + (height * r // rows) * stride
        for k in range(8):
            chunks.append(c.string_at(base + stride * k // 8, 64))
    return hash(b''.join(chunks))


class FrameGate:
    """Skip scale/encode/send while the sampled frame is unchanged.

    A refresh frame is still sent every `refresh` seconds so the
    adapter/TV recovers from any missed change and the GOP cadence
    does not stall indefinitely on a static desktop.
    """
    def __init__(self, refresh=2.0):
        self.refresh = refresh
        self.last = None
        self.sent_at = None
        self.skipped = 0

    def should_send(self, print_, now):
        if (print_ != self.last or self.sent_at is None
                or now - self.sent_at >= self.refresh):
            self.last, self.sent_at = print_, now
            return True
        self.skipped += 1
        return False


def _display_name(display=None, environ=None):
    """Local X display to capture (B8): explicit arg, else
    LD36_DISPLAY, else ':0'. Remote displays are refused: capture
    must stay on the device's own X server."""
    environ = os.environ if environ is None else environ
    name = display or environ.get('LD36_DISPLAY') or ':0'
    if not (isinstance(name, str) and name.startswith(':')
            and name[1:].replace('.', '', 1).isdigit()):
        raise RuntimeError('LD36_DISPLAY must be a local display like :0')
    return name.encode('ascii')


def run(count, pipe, display=None):
    continuous = count == 0 and pipe and os.environ.get('LD36_CONTROL') == '1'
    if os.geteuid() == 0 or not (continuous or 1 <= count <= 360):
        raise RuntimeError('invalid capture mode')
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.nice(8)
    x = c.CDLL('libX11.so.6')
    scale = bind(c.CDLL('libyuv.so'), 'ARGBScale', I, P, I, I, I, P, I, I, I, I)
    convert = bind(c.CDLL('libyuv.so'), 'ARGBToI420', I, P, I, P, I, P, I, P, I, I, I)
    d = bind(x, 'XOpenDisplay', P, S)(_display_name(display))
    if not d:
        raise RuntimeError('no display')
    root = bind(x, 'XDefaultRootWindow', L, P)(d)
    screen = bind(x, 'XDefaultScreen', I, P)(d)
    w, h = [bind(x, 'XDisplay' + n, I, P, I)(d, screen) for n in ('Width', 'Height')]
    if (w, h) != (1920, 1080):
        bind(x, 'XCloseDisplay', I, P)(d)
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
    max_fps, bitrate = star_caps(os.environ)
    graph = ('appsrc name=src is-live=true format=time do-timestamp=true '
             f'caps=video/x-raw,format=I420,width={ow},height={oh},framerate=6/1 '
             f'! openh264enc complexity=low multi-thread=1 bitrate={bitrate} qp-max=22 gop-size=18 '
             '! appsink name=sink sync=false max-buffers=2').encode('ascii')
    glib = c.CDLL('libglib-2.0.so.0')
    pipeline = bind(g, 'gst_parse_launch', P, S, P)(graph, c.byref(error))
    if not pipeline or error.value:
        text = _gst_error_text(glib, error.value)
        if pipeline:
            _teardown_gst(g, pipeline, None, None, None)
        bind(x, 'XCloseDisplay', I, P)(d)
        raise RuntimeError('pipeline creation failed: ' + text)
    bus = bind(g, 'gst_element_get_bus', P, P)(pipeline)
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
        text = _drain_bus(g, glib, bus)
        _teardown_gst(g, pipeline, src, sink, bus)
        bind(x, 'XCloseDisplay', I, P)(d)
        raise RuntimeError('pipeline start: ' + (text or 'no bus error'))
    plane = ow * oh
    rgb = None if native else c.create_string_buffer(plane * 4)
    pixels = c.create_string_buffer(plane * 3 // 2)
    addr = c.addressof(pixels)
    try:
        shared = (SharedCapture(x, d, screen, w, h)
                  if os.getenv('LD36_SHM') == '1' else None)
    except BaseException:
        _teardown_gst(g, pipeline, src, sink, bus)
        bind(x, 'XCloseDisplay', I, P)(d)
        raise
    start, cpu = time.monotonic(), time.process_time()
    total = 0
    samples = [0., 0., 0.]
    sent = 0
    gate = FrameGate()
    try:
        cadence = Cadence(max_fps=max_fps)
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
                if continuous and not gate.should_send(
                        fingerprint_at(m.data, m.stride, h), now):
                    continue  # static: skip scale/convert/encode/send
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
            if not b:
                raise RuntimeError('push failed')
            if fill(b, 0, pixels, len(pixels)) != len(pixels):
                # Not pushed yet: ownership is still ours to drop.
                bind(g, 'gst_mini_object_unref', None, P)(b)
                raise RuntimeError('push failed')
            if push(src, b):  # push takes ownership even on error
                raise RuntimeError('push failed')
            sample = pull(sink, 2000000000)
            for j, delta in enumerate((t1-t0, t2-t1, time.monotonic()-t2)):
                samples[j] += delta
            if not sample:
                text = _drain_bus(g, glib, bus)
                raise RuntimeError('encoder timeout: '
                                   + (text or 'no bus error'))
            try:
                encoded = buffer(sample)
                n = size(encoded)
                if not 5 <= n <= 1048500:
                    raise RuntimeError('frame size')
                data = c.create_string_buffer(n)
                if extract(encoded, 0, data, n) != n:
                    raise RuntimeError('short frame')
                types = nal_types(data.raw)
                if i == 0 and not {7, 8, 5}.issubset(types):
                    raise RuntimeError('no initial keyframe')
                total += n
                sent += 1
                if pipe:
                    sys.stdout.buffer.write(struct.pack('<I', n) + data.raw)
                    sys.stdout.buffer.flush()
            finally:
                release(sample)
    finally:
        text = _drain_bus(g, glib, bus)
        if text:
            print('gst bus error', text, file=sys.stderr)
        _teardown_gst(g, pipeline, src, sink, bus)
        if shared:
            shared.close(d)
        bind(x, 'XCloseDisplay', I, P)(d)
    print('capture/scale/encode ms',
          [round(t*1000/max(sent, 1), 1) for t in samples], file=sys.stderr)
    print('frames', sent, 'skipped_static', gate.skipped, 'bytes', total,
          'elapsed', round(time.monotonic()-start, 2),
          'cpu_seconds', round(time.process_time()-cpu, 2), file=sys.stderr)


if __name__ == '__main__':
    run(int(sys.argv[1]), sys.argv[2] == 'pipe')

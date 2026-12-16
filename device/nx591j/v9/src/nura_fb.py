"""NURA OS — acesso ao framebuffer com rotação de 90 graus.

O painel do NX591J é retrato (1080x1920) e o NURA OS é paisagem
(1920x1080). O MSM8953 não tem rotator de hardware (o MDP5 não), e o
driver fbdev do Xorg não expõe RandR rotation — então a rotação é feita
por software, aqui mesmo.

A rotação canônica é a mesma do Android para "landscape": o aparelho
girado 90 graus no sentido ANTIHORÁRIO. Nesse caso:

    paisagem (LX, LY)  ->  retrato (px, py)
        px = 1079 - LY        (topo da paisagem vai para a borda direita)
        py = LX               (esquerda da paisagem vai para o topo)

E o inverso, para o touch (que chega em coordenadas do painel):

    retrato (px, py)  ->  paisagem (LX, LY)
        LX = py
        LY = 1079 - px

O cairo gira cada quadro em RAM. Em BGRA, o quadro inteiro segue
para o framebuffer em uma copia sequencial com o stride do painel.
"""

import ctypes
import fcntl
import mmap
from time import perf_counter
import os

import cairo

try:
    _rotate90 = ctypes.CDLL(os.path.join(os.path.dirname(__file__),
                                       "nura_rotate.so")).nura_rotate90_rgb
    _rotate90.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                          ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int)
    _rotate90.restype = ctypes.c_int
except (OSError, AttributeError):
    _rotate90 = None

# --- ioctl / structs do framebuffer (uapi do Linux) ---------------------

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602


class _FbBitfield(ctypes.Structure):
    _fields_ = [
        ("offset", ctypes.c_uint32),
        ("length", ctypes.c_uint32),
        ("msb_right", ctypes.c_uint32),
    ]


class _FbVarScreeninfo(ctypes.Structure):
    _fields_ = [
        ("xres", ctypes.c_uint32), ("yres", ctypes.c_uint32),
        ("xres_virtual", ctypes.c_uint32), ("yres_virtual", ctypes.c_uint32),
        ("xoffset", ctypes.c_uint32), ("yoffset", ctypes.c_uint32),
        ("bits_per_pixel", ctypes.c_uint32), ("grayscale", ctypes.c_uint32),
        ("red", _FbBitfield), ("green", _FbBitfield),
        ("blue", _FbBitfield), ("transp", _FbBitfield),
        ("nonstd", ctypes.c_uint32), ("activate", ctypes.c_uint32),
        ("height", ctypes.c_uint32), ("width", ctypes.c_uint32),
        ("accel_flags", ctypes.c_uint32), ("pixclock", ctypes.c_uint32),
        ("left_margin", ctypes.c_uint32), ("right_margin", ctypes.c_uint32),
        ("upper_margin", ctypes.c_uint32), ("lower_margin", ctypes.c_uint32),
        ("hsync_len", ctypes.c_uint32), ("vsync_len", ctypes.c_uint32),
        ("sync", ctypes.c_uint32), ("vmode", ctypes.c_uint32),
        ("rotate", ctypes.c_uint32), ("colorspace", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32 * 4),
    ]


class _FbFixScreeninfo(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_char * 16), ("smem_start", ctypes.c_uint64),
        ("smem_len", ctypes.c_uint32), ("type", ctypes.c_uint32),
        ("type_aux", ctypes.c_uint32), ("visual", ctypes.c_uint32),
        ("xpanstep", ctypes.c_uint16), ("ypanstep", ctypes.c_uint16),
        ("ywrapstep", ctypes.c_uint16), ("line_length", ctypes.c_uint32),
        ("mmio_start", ctypes.c_ulong), ("mmio_len", ctypes.c_uint32),
        ("accel", ctypes.c_uint32), ("capabilities", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16 * 2),
    ]


class FramebufferError(RuntimeError):
    pass


class Framebuffer(object):
    """Framebuffer do painel, com apresentação rotacionada.

    mock=...  -> usa um arquivo comum no lugar do /dev/fb0 (testes
                 isolados, sem hardware).
    """

    def __init__(self, path="/dev/fb0", mock=None, layout="auto"):
        self.mock = mock
        self.path = path
        self.fd = -1
        self.map = None
        self.var = None
        self.fix = None
        self.xres = 0
        self.yres = 0
        self.bpp = 32
        self.stride = 0
        self.layout = layout       # 'bgra' (nativo do cairo) ou 'rgba'
        self.red_off = 2
        self.green_off = 1
        self.blue_off = 0
        self.alpha_off = 3
        try:
            self._open()
            self._setup_surfaces()
        except Exception:
            # M22: ioctl/mmap/setup que falha nao vaza o fd aberto.
            self.close()
            raise

    # ------------------------------------------------------------------
    # abertura
    # ------------------------------------------------------------------

    def _open(self):
        if self.mock:
            self.fd = os.open(self.mock, os.O_RDWR)
            self.xres, self.yres = 1080, 1920
            self.bpp, self.stride = 32, 4352
            self.var = None
            self.fix = None
            size = self.stride * self.yres
            self.map = mmap.mmap(self.fd, size, mmap.MAP_SHARED,
                                 prot=mmap.PROT_READ | mmap.PROT_WRITE)
            print("[nura-fb] MOCK %dx%d bpp=%d stride=%d" % (
                self.xres, self.yres, self.bpp, self.stride))
            if self.layout == "auto":
                self.layout = "bgra"
            if self.layout == "bgra":
                # XRGB8888 em little-endian: R no byte 2, G no 1, B no 0
                self.red_off, self.green_off = 2, 1
                self.blue_off, self.alpha_off = 0, 3
            else:
                # painel com R no byte 0 (raro, mas existe em fbdev/X11)
                self.red_off, self.green_off = 0, 1
                self.blue_off, self.alpha_off = 2, 3
            print("[nura-fb] mock layout=%s (R=%d G=%d B=%d A=%d)" % (
                self.layout, self.red_off, self.green_off,
                self.blue_off, self.alpha_off))
            return

        self.fd = os.open(self.path, os.O_RDWR)
        var = _FbVarScreeninfo()
        fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, var)
        fix = _FbFixScreeninfo()
        fcntl.ioctl(self.fd, FBIOGET_FSCREENINFO, fix)
        self.var = var
        self.fix = fix
        self.xres = var.xres
        self.yres = var.yres
        self.bpp = var.bits_per_pixel
        self.stride = fix.line_length
        if self.bpp != 32:
            raise FramebufferError(
                "framebuffer de %d bpp nao suportado (precisa de 32)" % self.bpp)
        size = self.stride * self.yres
        self.map = mmap.mmap(self.fd, size, mmap.MAP_SHARED,
                             prot=mmap.PROT_READ | mmap.PROT_WRITE)
        print("[nura-fb] %dx%d bpp=%d stride=%d (virt %dx%d)" % (
            self.xres, self.yres, self.bpp, self.stride,
            var.xres_virtual, var.yres_virtual))

        # detecta o layout de bytes real do painel
        self.red_off = var.red.offset // 8
        self.green_off = var.green.offset // 8
        self.blue_off = var.blue.offset // 8
        self.alpha_off = var.transp.offset // 8
        print("[nura-fb] offsets: R=%d G=%d B=%d A=%d (bits)  ->  bytes %d/%d/%d/%d" % (
            var.red.offset, var.green.offset, var.blue.offset, var.transp.offset,
            self.red_off, self.green_off, self.blue_off, self.alpha_off))
        if self.layout == "auto":
            if (self.red_off, self.green_off, self.blue_off) == (2, 1, 0):
                self.layout = "bgra"     # identico ao ARGB32 do cairo
            else:
                self.layout = "rgba"     # precisa trocar os canais
        print("[nura-fb] layout: %s" % self.layout)

    def _setup_surfaces(self):
        """Aloca uma superficie em RAM com o mesmo stride do painel."""
        self._mv = memoryview(self.map)
        self.stage = cairo.ImageSurface.create_for_data(
            bytearray(self.stride * self.yres), cairo.FORMAT_ARGB32,
            self.xres, self.yres, self.stride)
        self.stage_ctx = cairo.Context(self.stage)

    def close(self):
        """Idempotente (M22): zera fd/map antes de fechar, para um
        segundo close() nao fechar um fd ja reutilizado por outro."""
        self.stage = None
        self.stage_ctx = None
        try:
            import gc
            gc.collect()
        except Exception:
            pass
        mv = getattr(self, "_mv", None)
        if mv is not None:
            try:
                mv.release()
            except Exception:
                pass
            self._mv = None
        mapa, self.map = getattr(self, "map", None), None
        if mapa:
            try:
                mapa.close()
            except Exception as e:
                print("[nura-fb] aviso ao fechar: %s" % e)
        fd, self.fd = getattr(self, "fd", -1), -1
        if fd is not None and fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # geometria
    # ------------------------------------------------------------------

    def _matrix(self, rotation):
        """Matriz do cairo que leva a imagem (LX,LY) ate o painel.

        O deslocamento de meio pixel e o que faz o mapeamento cair exato
        nos pixels (sem amostragem "borrada" nas bordas).
        """
        if rotation == 90:
            # paisagem -> retrato girando o aparelho no sentido antihorario:
            #   px = 1079 - LY ,  py = LX
            return cairo.Matrix(xx=0.0, yx=1.0, xy=-1.0, yy=0.0,
                                x0=float(self.xres), y0=0.0)
        if rotation == 270:
            #   px = LY ,  py = 1919 - LX
            return cairo.Matrix(xx=0.0, yx=-1.0, xy=1.0, yy=0.0,
                                x0=0.0, y0=float(self.yres))
        raise ValueError("rotation deve ser 90 ou 270")

    def portrait_to_landscape(self, px, py):
        """Coordenada do painel (toque) -> coordenada da paisagem."""
        return py, self.xres - 1 - px

    def landscape_to_portrait(self, lx, ly):
        """Coordenada da paisagem -> coordenada do painel."""
        return self.xres - 1 - ly, lx

    # ------------------------------------------------------------------
    # apresentacao
    # ------------------------------------------------------------------

    def _ensure_open(self):
        if getattr(self, "map", None) is None or getattr(self, "fd", -1) < 0:
            raise FramebufferError("framebuffer ja fechado")

    def present(self, src_surface, rotation=90, timings=None):
        """Desenha a superficie (paisagem) no painel, ja rotacionada."""
        self._ensure_open()
        if timings is not None:
            start = perf_counter()
        if not self._present_native(src_surface, rotation):
            self._paint_stage(src_surface, rotation)
        if timings is not None:
            rotated = perf_counter()
        self._copy_stage()
        if timings is not None:
            timings[2] += rotated - start
            timings[3] += perf_counter() - rotated

    def _present_native(self, src, rotation):
        if (_rotate90 is None or rotation != 90 or
                not isinstance(src, cairo.ImageSurface) or
                src.get_format() not in (cairo.FORMAT_ARGB32, cairo.FORMAT_RGB24) or
                (src.get_width(), src.get_height()) != (self.yres, self.xres)):
            return False
        src.flush()
        self.stage.flush()
        source = ctypes.c_char.from_buffer(src.get_data())
        target = ctypes.c_char.from_buffer(self.stage.get_data())
        if not _rotate90(ctypes.byref(source), src.get_stride() // 4,
                         ctypes.byref(target), self.stride // 4,
                         self.yres, self.xres,
                         src.get_format() == cairo.FORMAT_RGB24):
            return False
        self.stage.mark_dirty()
        return True

    def _paint_stage(self, src_surface, rotation):
        ctx = self.stage_ctx
        ctx.save()
        try:
            ctx.set_matrix(self._matrix(rotation))
            ctx.set_source_surface(src_surface, 0, 0)
            ctx.get_source().set_filter(cairo.FILTER_NEAREST)
            ctx.paint()
        finally:
            ctx.restore()

    def _copy_stage(self):
        self.stage.flush()
        data = self.stage.get_data()
        dst = self._mv
        if self.layout == "bgra":
            dst[:] = data
            return
        w4 = self.xres * 4
        out = bytearray(w4)
        for y in range(self.yres):
            off = y * self.stride
            row = data[off:off + w4]
            out[self.red_off::4] = row[2::4]
            out[self.green_off::4] = row[1::4]
            out[self.blue_off::4] = row[0::4]
            if self.alpha_off not in (None, self.red_off,
                                      self.green_off, self.blue_off) and self.alpha_off < 4:
                out[self.alpha_off::4] = row[3::4]
            dst[off:off + w4] = out

    # ------------------------------------------------------------------
    # caminho legado (bytes) — mantido para compatibilidade
    # ------------------------------------------------------------------

    def blit_rotated(self, src, src_w, src_h, rotation=90):
        """Escreve um buffer ARGB32 (bytes) no painel, rotacionado.

        Só para testes antigos; o caminho normal é `present()`.
        """
        surf = cairo.ImageSurface.create_for_data(
            bytearray(src), cairo.FORMAT_ARGB32, src_w, src_h, src_w * 4)
        self.present(surf, rotation=rotation)

    def blit(self, src, src_w, src_h):
        """Escreve sem rotacionar (modo retrato)."""
        self._ensure_open()
        surf = cairo.ImageSurface.create_for_data(
            bytearray(src), cairo.FORMAT_ARGB32, src_w, src_h, src_w * 4)
        self.stage_ctx.set_source_surface(surf, 0, 0)
        self.stage_ctx.paint()
        self._copy_stage()

"""Vector boot identity and progress driven only by desktop milestones."""
import cairo
import time

import nura_theme as T
from nura_ui import Painter, draw_nura_wordmark


class NativeBoot:
    LABELS = ("Preparando a entrada de toque…", "Preparando os recursos do desktop…",
              "Desenhando a área de trabalho…", "Área de trabalho pronta")
    VALUES = (0.0, 0.3, 0.7, 1.0)
    REGION = (480, 745, 960, 160)
    LOGO_REGION = (300, 340, 1320, 240)

    def __init__(self, clock=time.monotonic, sleep=time.sleep, duration=6.0, hold=0.7):
        self.clock, self.sleep = clock, sleep
        self.duration, self.hold = max(0.1, duration), max(0, hold)
        self.started = None
        self.available = 0.0
        self.base = cairo.ImageSurface(cairo.FORMAT_RGB24, 1920, 1080)
        c = cairo.Context(self.base)
        c.set_source_rgb(0.009, 0.019, 0.031)
        c.paint()
        glow = cairo.RadialGradient(960, 450, 10, 960, 450, 760)
        glow.add_color_stop_rgba(0, 0.02, 0.25, 0.30, 0.48)
        glow.add_color_stop_rgba(1, 0, 0, 0, 0)
        c.set_source(glow)
        c.paint()
        # Render a sharp vector mask once, then shade it with metallic light.
        mask = cairo.ImageSurface(cairo.FORMAT_A8, 1920, 1080)
        self.logo_mask = mask
        draw_nura_wordmark(Painter(cairo.Context(mask), T.Theme("neon")), 960, 455, 158)
        for dx, dy, alpha in ((0, 6, 0.85), (-2, 0, 0.14), (2, 0, 0.14), (0, -2, 0.25)):
            c.set_source_rgba(0.03, 0.63, 0.76, alpha)
            c.mask_surface(mask, dx, dy)
        metal = cairo.LinearGradient(0, 380, 0, 530)
        for pos, color in ((0, (0.77, 0.88, 0.94)), (0.33, (0.97, 0.99, 1)),
                           (0.49, (0.32, 0.43, 0.51)), (0.60, (0.68, 0.83, 0.89)),
                           (1, (0.23, 0.41, 0.49))):
            metal.add_color_stop_rgb(pos, *color)
        c.set_source(metal)
        c.mask_surface(mask)
        c.save()
        c.rectangle(1150, 340, 500, 220)
        c.clip()
        cyan = cairo.LinearGradient(0, 380, 0, 530)
        cyan.add_color_stop_rgb(0, 0.58, 0.98, 1)
        cyan.add_color_stop_rgb(0.5, 0.03, 0.48, 0.65)
        cyan.add_color_stop_rgb(1, 0.06, 0.82, 0.91)
        c.set_source(cyan)
        c.mask_surface(mask)
        c.restore()
        c.set_source_rgba(0.12, 0.77, 0.9, 0.16)
        c.set_line_width(1)
        for points in (((160, 320), (240, 240), (560, 240)),
                       ((1360, 240), (1680, 240), (1760, 320)),
                       ((160, 640), (240, 720), (400, 720)),
                       ((1520, 720), (1680, 720), (1760, 640))):
            c.move_to(*points[0])
            for point in points[1:]:
                c.line_to(*point)
        c.stroke()
        c.set_source_rgba(0.12, 0.77, 0.9, 0.16)
        c.set_line_width(1)
        for left, right in ((140, 280), (1640, 1780)):
            c.move_to(left, 455)
            c.line_to(right, 455)
        c.stroke()
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 1920, 1080)
        self.ctx = cairo.Context(self.surface)
        self.ctx.set_source_surface(self.base)
        self.ctx.paint()
        self.step = 0
        self.fraction = 0.0
        self.panel = None
        self.panel_ctx = None
        self._fb = None

    def __call__(self, fb, step):
        if not isinstance(step, int) or not 1 <= step <= 4:
            raise ValueError("Unknown boot milestone")
        if step <= self.step:
            return
        if self.started is None:
            self.started = self.clock()
        self.step, self.available = step, self.VALUES[step - 1]
        self._tick(fb)

    def _tick(self, fb):
        t = min(1.0, max(0.0, (self.clock() - self.started) / self.duration))
        # Presentation eases toward completed work; it never invents a milestone.
        self.fraction = min(self.available, t * t * (3 - 2 * t))
        if self.fraction >= 1:
            label = "Área de trabalho pronta"
        elif self.fraction >= 0.3 and self.step >= 3:
            label = "Recursos do desktop preparados"
        elif self.step >= 2:
            label = "Entrada e gestos preparados"
        else:
            label = "Iniciando NurArm OS…"
        self._draw(self.fraction, label)
        self._present(fb)

    def finish(self, fb):
        if self.step != 4:
            raise RuntimeError("Desktop is not ready")
        while self.fraction < 1:
            start = self.clock()
            self._tick(fb)
            if self.fraction < 1:
                self.sleep(max(0, 1 / 24 - (self.clock() - start)))
        # Keep the completed bar visible before revealing the desktop.
        self.sleep(self.hold)

    def reveal(self, fb, desktop):
        if self.fraction != 1 or self.step != 4:
            raise RuntimeError("Boot presentation is incomplete")
        if self.panel is None or self._fb is not fb:
            fb.present(desktop, rotation=90)
            return
        if not fb._present_native(desktop, 90):
            fb._paint_stage(desktop, 90)
        fb.stage.flush()
        c = cairo.Context(self.panel)
        for alpha in (1 / 3, 1 / 2, 1):
            start = self.clock()
            c.set_source_surface(fb.stage)
            c.paint_with_alpha(alpha)
            self.panel.flush()
            fb.map[:] = self.panel.get_data()
            self.sleep(max(0, 0.08 - (self.clock() - start)))

    def _draw(self, fraction, label):
        c = self.ctx
        c.save()
        c.rectangle(*self.LOGO_REGION)
        c.clip()
        c.set_source_surface(self.base)
        c.paint()
        if 0 < fraction < 1:
            center = 300 + 1320 * fraction
            sweep = cairo.LinearGradient(center - 110, 0, center + 110, 0)
            sweep.add_color_stop_rgba(0, 0.70, 0.95, 1, 0)
            sweep.add_color_stop_rgba(0.5, 0.85, 0.98, 1, 0.70)
            sweep.add_color_stop_rgba(1, 0.70, 0.95, 1, 0)
            c.set_source(sweep)
            c.mask_surface(self.logo_mask)
        c.restore()
        c.save()
        c.rectangle(*self.REGION)
        c.clip()
        c.set_source_surface(self.base)
        c.paint()
        T.rounded_rect(c, 526, 765, 868, 32, 12)
        c.set_source_rgba(0.04, 0.51, 0.66, 0.45)
        c.set_line_width(1)
        c.stroke()
        T.rounded_rect(c, 534, 773, 852, 16, 8)
        c.set_source_rgb(0.035, 0.12, 0.16)
        c.fill()
        if fraction:
            gradient = cairo.LinearGradient(540, 0, 1380, 0)
            gradient.add_color_stop_rgb(0, 0.03, 0.47, 0.72)
            gradient.add_color_stop_rgb(1, 0.14, 0.91, 0.97)
            T.rounded_rect(c, 534, 773, 852 * fraction, 16, 8)
            c.set_source(gradient)
            c.fill()
        width = T.text_width(c, label, 25)
        T.text(c, label, 960 - width / 2, 844, 25, (0.64, 0.79, 0.84))
        c.restore()

    def _present(self, fb):
        native = (fb.xres, fb.yres, fb.stride, fb.bpp, fb.red_off, fb.green_off, fb.blue_off)
        if native != (1080, 1920, 4352, 32, 2, 1, 0):
            fb.present(self.surface, rotation=90)
            return
        first = self.panel is None or self._fb is not fb
        if first:
            self.panel = cairo.ImageSurface.create_for_data(
                bytearray(4352 * 1920), cairo.FORMAT_RGB24, 1080, 1920, 4352)
            self.panel_ctx = cairo.Context(self.panel)
            self.panel_ctx.set_matrix(cairo.Matrix(0, 1, -1, 0, 1080, 0))
            self._fb = fb
        c = self.panel_ctx
        c.save()
        if not first:
            for region in (self.REGION, self.LOGO_REGION):
                c.rectangle(*region)
            c.clip()
        c.set_source_surface(self.surface)
        c.paint()
        c.restore()
        self.panel.flush()
        data = self.panel.get_data()
        if first:
            fb.map[:] = data
        else:
            # Canonical rotation maps the status region to these panel rows.
            for x, y, w, h in (self.REGION, self.LOGO_REGION):
                left = 1080 - y - h
                for row in range(x, x + w):
                    start = row * 4352 + left * 4
                    fb.map[start:start + h * 4] = data[start:start + h * 4]

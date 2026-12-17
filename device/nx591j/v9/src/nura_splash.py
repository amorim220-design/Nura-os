"""NURA OS — animacao de inicializacao (NURA Splash).

Toca a animacao de boot do NURA (frames PNG extraidos do video de
referencia) diretamente no framebuffer, em paisagem, com a mesma
rotacao de software do desktop.

Se os frames nao estiverem presentes no aparelho, cai num modo
PROCEDURAL (desenhado em cairo, sem nenhum arquivo externo) — o
sistema sempre entra com uma animacao coerente com a identidade.

Nao depende de X11, de GPU, de rede nem de nenhum recurso externo.
"""

import base64
import glob
import io
import json
import math
import os
import time

import cairo

import nura_theme as T

DEFAULT_DIRS = [
    "/usr/share/nura/splash",
    "/usr/local/share/nura/splash",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets",
                 "splash"),
]


def find_frame_dir(dirs=None):
    """Acha o diretorio com os frames da animacao."""
    for d in (dirs or DEFAULT_DIRS):
        if not d:
            continue
        d = os.path.abspath(d)
        if os.path.isdir(d):
            # Manifesto da intro NurArm manda nos frames (png ou
            # png.b64 embutido em texto); sem manifesto, png soltos.
            try:
                with open(os.path.join(d, "clip.json")) as fh:
                    meta = json.loads(fh.read())
                names = meta["frames"]
                found = [os.path.join(d, n) for n in names
                         if os.path.isfile(os.path.join(d, n))]
                if len(found) == len(names) and found:
                    return d, found
            except (OSError, ValueError, KeyError, TypeError):
                pass
            found = sorted(glob.glob(os.path.join(d, "*.png")))
            if found:
                return d, found
    return None, []


class Splash(object):
    """Animacao de boot do NURA."""

    def __init__(self, dirs=None, fps=30, loop=True):
        self.dir, self.files = find_frame_dir(dirs)
        # B14: fps<=0 dividia por zero em play(); teto evita busy loop.
        try:
            fps = int(fps)
        except (TypeError, ValueError):
            fps = 30
        self.fps = min(120, max(1, fps))
        self.loop = loop
        self.surface = None
        self.ctx = None
        self.w = 1920
        self.h = 1080
        self._cache = {}
        self._cache_order = []
        self._next_index = 0

    # ------------------------------------------------------------------
    # frames em disco
    # ------------------------------------------------------------------

    def has_frames(self):
        return bool(self.files)

    def frame_count(self):
        return len(self.files)

    def load_frame(self, index):
        """Carrega um frame (com cache LRU de 8 frames)."""
        if not self.files:
            return None
        index %= len(self.files)
        if index in self._cache:
            return self._cache[index]
        try:
            path = self.files[index]
            if path.endswith(".b64"):
                with open(path, "rb") as fh:
                    raw = base64.b64decode(fh.read())
                surf = cairo.ImageSurface.create_from_png(io.BytesIO(raw))
            else:
                surf = cairo.ImageSurface.create_from_png(path)
        except Exception:
            return None
        self._cache[index] = surf
        self._cache_order.append(index)
        while len(self._cache_order) > 8:
            old = self._cache_order.pop(0)
            self._cache.pop(old, None)
        return surf

    # ------------------------------------------------------------------
    # superficie
    # ------------------------------------------------------------------

    def surface_for(self, w=1920, h=1080):
        if self.surface is None or self.w != w or self.h != h:
            self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            self.ctx = cairo.Context(self.surface)
            self.w, self.h = w, h
        return self.surface

    def clear(self):
        s = self.surface_for()
        self.ctx.set_operator(cairo.OPERATOR_SOURCE)
        self.ctx.set_source_rgb(0, 0, 0)
        self.ctx.paint()
        self.ctx.set_operator(cairo.OPERATOR_OVER)

    # ------------------------------------------------------------------
    # desenho
    # ------------------------------------------------------------------

    def draw_frame(self, index):
        """Desenha o frame 'index' (do disco) na superficie."""
        surf = self.load_frame(index)
        if surf is None:
            return False
        s = self.surface_for()
        c = self.ctx
        c.set_operator(cairo.OPERATOR_SOURCE)
        c.set_source_rgb(0, 0, 0)
        c.paint()
        c.set_operator(cairo.OPERATOR_OVER)
        # centraliza mantendo proporcao
        sw, sh = surf.get_width(), surf.get_height()
        k = min(self.w / float(sw), self.h / float(sh))
        dw, dh = sw * k, sh * k
        c.save()
        try:
            c.translate((self.w - dw) / 2.0, (self.h - dh) / 2.0)
            c.scale(k, k)
            c.set_source_surface(surf, 0, 0)
            c.get_source().set_filter(cairo.FILTER_BILINEAR)
            c.paint()
        finally:
            c.restore()
        return True

    def draw_procedural(self, t, theme=None):
        """Animacao vetorial (fallback sem nenhum arquivo).

        Sequencia: flare de luz -> particulas -> anel + triangulo ->
        "NURA OS" aparecendo. Mesma identidade do video de referencia.
        """
        s = self.surface_for()
        c = self.ctx
        w, h = self.w, self.h
        th = theme or T.Theme("neon")
        c.set_operator(cairo.OPERATOR_SOURCE)
        c.set_source_rgb(0, 0, 0)
        c.paint()
        c.set_operator(cairo.OPERATOR_OVER)

        cx, cy = w * 0.5, h * 0.48
        R = h * 0.42

        # --- flare de luz inicial (0 .. 0.45 s) ---
        if t < 0.55:
            k = t / 0.55
            x = w * (0.5 - 0.45 * k)
            c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2],
                              0.75 * (1.0 - abs(k - 0.5) * 1.2))
            c.set_line_width(3.0)
            c.move_to(x - 260, cy)
            c.line_to(x + 260, cy)
            c.stroke()
            for i in range(10, 0, -1):
                c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2],
                                  0.05 * (1.0 - i / 10.0))
                c.set_line_width(i * 5)
                c.move_to(x - 260, cy)
                c.line_to(x + 260, cy)
                c.stroke()

        # --- particulas (a partir de 0.35 s) ---
        if t > 0.35:
            n = 90
            for i in range(n):
                a = (i * 2.399) % 6.2831853
                rad = ((i * 37) % 100) / 100.0
                drift = (t * 0.5 + rad) % 1.0
                ang = a + t * 0.6
                px = cx + math.cos(ang) * R * (0.35 + drift * 0.62)
                py = cy + math.sin(ang) * R * (0.35 + drift * 0.62)
                alpha = 0.35 * (1.0 - drift) * min(1.0, (t - 0.35) * 3)
                c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2],
                                  alpha)
                c.rectangle(px, py, 2.0, 2.0)

        # --- anel + triangulo (a partir de 0.7 s) ---
        if t > 0.7:
            k = min(1.0, (t - 0.7) / 0.9)
            c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.5)
            c.set_line_width(2.0)
            c.arc(cx, cy, R * 0.86, 0, 6.2831853)
            c.stroke()
            c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.22)
            c.set_line_width(1.0)
            c.arc(cx, cy, R * 1.02, 0, 6.2831853)
            c.stroke()
            # arcos girando
            for i in range(3):
                a0 = t * (1.2 + i * 0.4) + i * 2.1
                c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2],
                                  0.55 - i * 0.12)
                c.set_line_width(2.0)
                c.arc(cx, cy, R * (0.92 + i * 0.06), a0, a0 + 1.1)
                c.stroke()

            s2 = R * 0.60 * k
            tri = [(cx, cy - s2), (cx + s2 * 0.90, cy + s2 * 0.62),
                   (cx - s2 * 0.90, cy + s2 * 0.62)]
            for i in range(9, 0, -1):
                c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.04)
                c.set_line_width(i * 2.4)
                c.move_to(tri[0][0], tri[0][1])
                c.line_to(tri[1][0], tri[1][1])
                c.line_to(tri[2][0], tri[2][1])
                c.close_path()
                c.stroke()
            c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.95)
            c.set_line_width(3.0)
            c.move_to(tri[0][0], tri[0][1])
            c.line_to(tri[1][0], tri[1][1])
            c.line_to(tri[2][0], tri[2][1])
            c.close_path()
            c.stroke()

        # --- "NURA OS" (a partir de 1.9 s) ---
        if t > 1.9:
            k = min(1.0, (t - 1.9) / 0.8)
            alpha = k
            size = int(h * 0.115)
            w_nura = T.text_width(c, "NURA", size, "bold")
            w_os = T.text_width(c, " OS", size, "bold")
            x = cx - (w_nura + w_os) / 2.0
            c.set_source_rgba(0.93, 0.95, 0.98, alpha)
            T.text(c, "NURA", x, cy + R * 0.42, size, (0.93, 0.95, 0.98),
                   "bold")
            c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], alpha)
            T.text(c, " OS", x + w_nura, cy + R * 0.42, size, th.accent, "bold")

        # --- barra de progresso (a partir de 1.2 s) ---
        if t > 1.2:
            k = min(1.0, (t - 1.2) / 1.8)
            bw = w * 0.34
            bx = cx - bw / 2.0
            by = h * 0.86
            c.set_source_rgba(1, 1, 1, 0.10)
            c.rectangle(bx, by, bw, 4)
            c.fill()
            c.set_source_rgba(th.accent[0], th.accent[1], th.accent[2], 0.9)
            c.rectangle(bx, by, bw * k, 4)
            c.fill()
        return True

    # ------------------------------------------------------------------
    # execucao
    # ------------------------------------------------------------------

    def play(self, fb, duration=None, frames=None, on_frame=None):
        """Toca a animacao no framebuffer. Devolve o numero de frames."""
        self.surface_for()
        dt = 1.0 / self.fps
        t0 = time.monotonic()
        n = 0
        limit = frames if frames is not None else duration
        while True:
            t = time.monotonic() - t0
            if self.has_frames():
                if duration is not None and duration > 0 and frames is None:
                    idx = min(len(self.files) - 1, int(t / duration * len(self.files)))
                else:
                    idx = self._next_index % len(self.files)
                self.draw_frame(idx)
                self._next_index += 1
            else:
                self.draw_procedural(t)
            fb.present(self.surface, rotation=90)
            n += 1
            if on_frame:
                try:
                    on_frame(n, t)
                except Exception:
                    pass
            if limit is not None:
                if isinstance(limit, int) and n >= limit:
                    break
                if duration is not None and t >= duration:
                    break
            else:
                break
            time.sleep(max(0.0, dt - (time.monotonic() - t0 - t)))
        return n

    def play_once_procedural(self, fb, duration=3.5):
        """Modo procedural completo (sem frames em disco)."""
        self.surface_for()
        dt = 1.0 / self.fps
        t0 = time.monotonic()
        n = 0
        while True:
            t = time.monotonic() - t0
            self.draw_procedural(t)
            fb.present(self.surface, rotation=90)
            n += 1
            if t >= duration:
                break
            # B14: dorme so o restante do frame.
            time.sleep(max(0.0, dt - (time.monotonic() - t0 - t)))
        return n


class BootProgress:
    """Intro NurArm animada com barra presa a etapas reais do desktop.

    A animacao (frames do video) avanca no ritmo do video, mas nunca
    passa da fracao correspondente a etapa real ja concluida: etapa 1
    libera 25% dos frames, etapa 2 libera 50%, e assim por diante. A
    barra e o percentual mostram somente a etapa real; nada e
    inventado por tempo. Ao concluir (etapa 4), o restante da intro
    e apresentado de forma comprimida (teto de ~2,5 s) para nao
    atrasar o desktop pronto, o quadro final fica um instante e o
    desktop e revelado.

    Audio: som de inicializacao do video, tocado uma vez se houver
    saida validada (gate em nura_boot_media.start_audio); sem PCM/
    aplay/aprovacao, segue silencioso sem travar o boot.
    """

    LABELS = (
        "Detectando a tela de toque…",
        "Carregando os recursos do desktop…",
        "Desenhando a área de trabalho…",
        "Área de trabalho pronta",
    )
    STEPS = 4

    @staticmethod
    def fraction_for_step(step):
        return min(1.0, max(0.0, step / float(BootProgress.STEPS)))

    @staticmethod
    def frame_index(elapsed, duration, fps, step, frames):
        """Frame pelo tempo, limitado a etapa real concluida."""
        if frames <= 0:
            return 0
        by_time = int(elapsed * fps)
        cap = int(BootProgress.fraction_for_step(step) * frames)
        return max(0, min(frames - 1, by_time, max(0, cap - 1) if step < 4 else frames - 1))

    def __init__(self, intro_dir=None, audio=True):
        import threading
        self._threading = threading
        self.step = 0
        self._fb = None
        self._thread = None
        self._done = threading.Event()
        self._started = None
        self._audio_proc = None
        self._want_audio = audio
        self.clip = None
        try:
            from nura_boot_media import IntroClip, INTRO
            clip = IntroClip(intro_dir or INTRO)
            if not clip.draw_frame(0):
                raise ValueError("Missing intro frame")
            self.clip = clip
            splash = clip
        except (ImportError, OSError, ValueError, KeyError, TypeError):
            splash = Splash()
            splash.draw_procedural(3.5)
        self.surface = splash.surface
        self.ctx = splash.ctx

    # -- audio ------------------------------------------------------
    def _start_audio(self):
        if not self._want_audio or self.clip is None:
            return
        try:
            from nura_boot_media import INTRO, start_audio
            self._audio_proc = start_audio(
                str(INTRO.parent / "nura-boot-audio.wav"))
        except Exception as exc:  # audio nunca trava o boot
            print("[nura-splash] audio indisponivel: %s" % exc)
            self._audio_proc = None

    def _stop_audio(self):
        if self._audio_proc is None:
            return
        try:
            from nura_boot_media import stop_audio
            stop_audio(self._audio_proc)
        except Exception:
            pass
        self._audio_proc = None

    # -- desenho ----------------------------------------------------
    def _overlay(self):
        """Cobre a barra decorativa do video e desenha a real."""
        c = self.ctx
        step = max(1, self.step)
        frac = self.fraction_for_step(step)
        # faixa inferior: esconde linhas/barra gravadas no video
        c.set_source_rgba(0.01, 0.04, 0.07, 0.92)
        c.rectangle(0, 790, 1920, 290)
        c.fill()
        c.save()
        try:
            c.select_font_face("monospace")
            c.set_font_size(27)
            y = 852
            for i, label in enumerate(self.LABELS, 1):
                if i < step or step == 4:
                    mark, rgb = "[OK]", (0.35, 0.95, 0.75)
                elif i == step:
                    mark, rgb = "[..]", (0.55, 0.88, 1.0)
                else:
                    mark, rgb = "[  ]", (0.40, 0.52, 0.62)
                c.set_source_rgb(*rgb)
                c.move_to(560, y)
                c.show_text("> %s %s" % (label, mark))
                y += 38
            # barra real + percentual
            bx, bw, by = 560, 800, 1012
            c.set_source_rgba(1, 1, 1, 0.14)
            c.rectangle(bx, by, bw, 14)
            c.fill()
            c.set_source_rgb(0.15, 0.83, 1.0)
            c.rectangle(bx, by, bw * frac, 14)
            c.fill()
            c.set_font_size(30)
            c.set_source_rgb(0.75, 0.93, 1.0)
            c.move_to(bx + bw + 24, by + 13)
            c.show_text("%d%%" % round(frac * 100))
        finally:
            c.restore()

    def _present(self, fb, index=None):
        if self.clip is not None and index is not None:
            if not self.clip.draw_frame(index):
                return
            self.surface, self.ctx = self.clip.surface, self.clip.ctx
        self._overlay()
        fb.present(self.surface, rotation=90)

    def _animate(self):
        fb = self._fb
        clip = self.clip
        self._started = time.monotonic()
        self._start_audio()
        last = -1
        while not self._done.is_set():
            elapsed = time.monotonic() - self._started
            idx = self.frame_index(elapsed, clip.duration, clip.fps,
                                   max(1, self.step), clip.frame_count())
            if idx != last:
                self._present(fb, idx)
                last = idx
            if self.step >= 4 and idx >= clip.frame_count() - 1:
                break
            self._done.wait(1.0 / max(1, clip.fps))

    # -- interface usada pelo shell ---------------------------------
    def __call__(self, fb, step):
        if not isinstance(step, int) or not 1 <= step <= 4:
            raise ValueError("Unknown boot milestone")
        self._fb = fb
        self.step = max(self.step, step)
        if self.clip is None:
            self._present(fb)
            return
        if self._thread is None:
            self._thread = self._threading.Thread(
                target=self._animate, daemon=True)
            self._thread.start()

    def finish(self, fb):
        """Desktop pronto: completa a intro sem atrasar alem do teto."""
        self._fb = fb
        self.step = 4
        if self.clip is None:
            self._present(fb)
            return
        # Se a animacao ainda esta longe do fim, comprime o restante
        # em no maximo ~2,5 s apresentando frames amostrados.
        deadline = time.monotonic() + 2.5
        frames = self.clip.frame_count()
        if self._thread is not None:
            # espera curta pelo ritmo natural antes de comprimir
            self._thread.join(timeout=0.3)
        if self._thread is not None and self._thread.is_alive():
            self._done.set()
            self._thread.join(timeout=1.0)
        elapsed = time.monotonic() - (self._started or time.monotonic())
        idx = self.frame_index(elapsed, self.clip.duration,
                               self.clip.fps, 4, frames)
        while idx < frames - 1 and time.monotonic() < deadline:
            idx = min(frames - 1, idx + max(1, frames // 20))
            self._present(fb, idx)
            time.sleep(0.05)
        self._present(fb, frames - 1)
        time.sleep(0.4)
        self._stop_audio()

    def reveal(self, fb, desktop):
        self._done.set()
        self._stop_audio()
        fb.present(desktop, rotation=90)


def main():
    import argparse
    from nura_fb import Framebuffer

    ap = argparse.ArgumentParser(description="NURA Splash")
    ap.add_argument("--dir", default=None, help="diretorio dos frames")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--frames", type=int, default=None)
    ap.add_argument("--info", action="store_true")
    args = ap.parse_args()

    sp = Splash(dirs=[args.dir] if args.dir else None, fps=args.fps)
    if args.info:
        print("frames: %s (%d)" % (sp.dir, sp.frame_count()))
        return
    fb = Framebuffer()
    if sp.has_frames():
        sp.play(fb, duration=args.duration, frames=args.frames)
    else:
        print("[nura-splash] sem frames: usando animacao procedural")
        sp.play_once_procedural(fb, duration=args.duration or 3.5)
    fb.close()


if __name__ == "__main__":
    main()

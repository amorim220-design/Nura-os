"""Bounded CPU-only intro playback. Never load or enable audio drivers."""
import json
import hashlib
import os
from pathlib import Path
import re
import subprocess
import time
import zlib
import cairo

from nura_splash import Splash

def _intro_dir():
    here = Path(__file__).resolve().parent
    for cand in (Path("/usr/share/nura/assets/splash"),
                 Path("/usr/share/nura/assets/boot-intro"),
                 here / ".." / ".." / "assets" / "splash",
                 here / ".." / "assets" / "splash"):
        if (cand / "clip.json").is_file():
            return cand
    return Path("/usr/share/nura/assets/splash")


INTRO = _intro_dir()
AUDIO_APPROVAL = Path("/var/lib/nura/boot-audio-approved")
CARD = Path("/proc/asound/NX591J/id")


class IntroClip(Splash):
    def __init__(self, directory=INTRO):
        directory = Path(directory)
        metadata = json.loads((directory / "clip.json").read_text())
        duration, fps, names = metadata["duration"], metadata["fps"], metadata["frames"]
        if (metadata.get("version") != 1 or not isinstance(duration, (float, int)) or
                not 0 < duration <= 20 or not isinstance(fps, int) or not 1 <= fps <= 24 or
                not isinstance(names, list) or len(names) != round(duration * fps) or
                len(set(names)) != len(names) or
                any(not isinstance(n, str) or not re.fullmatch(r"frame_[0-9]{4}\.png(\.b64)?", n) for n in names)):
            raise ValueError("Invalid intro manifest")
        paths = [directory / name for name in names]
        if any(not p.is_file() or p.is_symlink() for p in paths):
            raise ValueError("Missing intro frames")
        super().__init__(dirs=[str(directory)], fps=fps, loop=False)
        self.files = [str(p) for p in paths]
        self.duration = float(duration)

    def load_frame(self, index):
        frame = super().load_frame(index)
        while len(self._cache_order) > 2:
            self._cache.pop(self._cache_order.pop(0), None)
        if frame is not None and (frame.get_width() > 1920 or frame.get_height() > 1080):
            raise ValueError("Intro frame too large")
        return frame

    def play_timed(self, fb, clock=time.monotonic, sleep=time.sleep, audio=None):
        if not self.draw_frame(0):
            raise ValueError("Intro frame unreadable")
        started = clock()
        if audio:
            audio()
        last = -1
        presentations = 0
        while True:
            elapsed = clock() - started
            index = min(len(self.files) - 1, int(elapsed * self.fps))
            if index != last:
                if not self.draw_frame(index):
                    raise ValueError("Intro frame unreadable")
                fb.present(self.surface, rotation=90)
                presentations += 1
                last = index
            if elapsed >= self.duration:
                break
            deadline = min(self.duration, (index + 1) / self.fps)
            sleep(max(0, deadline - (clock() - started)))
        return presentations


class PanelClip:
    """Compact frames already rotated on the PC; integer scaling only."""

    SIZE = 1440 * 640

    def __init__(self, directory=INTRO):
        self.directory = Path(directory)
        metadata = json.loads((self.directory / "native.json").read_text())
        if any(metadata.get(k) != v for k, v in
               {"version": 2, "width": 360, "height": 640,
                "stride": 1440, "layout": "bgra"}.items()):
            raise ValueError("Unexpected panel format")
        self.fps, self.duration = metadata["fps"], metadata["duration"]
        self.frames = metadata["frames"]
        if (not isinstance(self.fps, int) or not 1 <= self.fps <= 24 or
                not isinstance(self.duration, (int, float)) or not 0 < self.duration <= 20 or
                not isinstance(self.frames, list) or len(self.frames) != round(self.fps * self.duration)):
            raise ValueError("Invalid panel timeline")
        for index, entry in enumerate(self.frames):
            if (entry.get("file") != "panel_%04d.z" % index or
                    not re.fullmatch(r"[a-f0-9]{64}", entry.get("sha256", ""))):
                raise ValueError("Invalid panel entry")
            path = self.directory / entry["file"]
            if not path.is_file() or path.is_symlink():
                raise ValueError("Missing panel frame")

    def load_frame(self, index):
        entry = self.frames[index]
        with open(self.directory / entry["file"], "rb") as stream:
            compressed = stream.read(4 * 1024 * 1024 + 1)
        if len(compressed) > 4 * 1024 * 1024 or hashlib.sha256(compressed).hexdigest() != entry["sha256"]:
            raise ValueError("Panel frame hash failed")
        decoder = zlib.decompressobj()
        raw = decoder.decompress(compressed, self.SIZE + 1)
        if len(raw) != self.SIZE or not decoder.eof or decoder.unused_data:
            raise ValueError("Panel frame size failed")
        return raw

    def present_frame(self, fb, raw):
        data = bytearray(raw)
        surface = cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, 360, 640, 1440)
        c = fb.stage_ctx
        c.save()
        try:
            c.set_operator(cairo.OPERATOR_SOURCE)
            c.scale(3, 3)
            c.set_source_surface(surface)
            c.get_source().set_filter(cairo.FILTER_NEAREST)
            c.paint()
        finally:
            c.restore()
            # Release the per-frame source retained by cairo.
            c.set_source_rgb(0, 0, 0)
        fb.stage.flush()
        fb.map[:] = fb.stage.get_data()

    def play_timed(self, fb, clock=time.monotonic, sleep=time.sleep, audio=None):
        if (fb.xres, fb.yres, fb.stride, fb.bpp, fb.red_off, fb.green_off, fb.blue_off) != (
                1080, 1920, 4352, 32, 2, 1, 0):
            raise ValueError("Panel format changed; refusing direct frames")
        raw = self.load_frame(0)
        started = clock()
        if audio:
            audio()
        last = -1
        presentations = 0
        decode_time = copy_time = 0.0
        while True:
            elapsed = clock() - started
            index = min(len(self.frames) - 1, int(elapsed * self.fps))
            if index != last:
                if index != 0:
                    t0 = clock()
                    raw = self.load_frame(index)
                    decode_time += clock() - t0
                t0 = clock()
                self.present_frame(fb, raw)
                copy_time += clock() - t0
                presentations += 1
                last = index
            if clock() - started >= self.duration:
                break
            deadline = min(self.duration, (index + 1) / self.fps)
            sleep(max(0, deadline - (clock() - started)))
        print("[nura-media] frames=%d elapsed=%.3f decode=%.3f copy=%.3f" %
              (presentations, clock() - started, decode_time, copy_time))
        return presentations


def start_audio(wav, approved=AUDIO_APPROVAL, card=CARD, executable="/usr/bin/aplay"):
    if not Path(approved).is_file():
        print("[nura-media] audio pending hardware validation")
        return None
    if not Path(wav).is_file() and Path(str(wav) + ".b64").is_file():
        # Audio embutido em texto: decodifica uma vez para /tmp.
        try:
            import base64 as _b64
            raw = _b64.b64decode(Path(str(wav) + ".b64").read_bytes())
            tmp = Path("/tmp/nura-boot-audio.wav")
            tmp.write_bytes(raw)
            os.chmod(tmp, 0o600)
            wav = tmp
        except (OSError, ValueError):
            pass
    if not Path(card).is_file() or not Path(wav).is_file() or not os.access(executable, os.X_OK):
        print("[nura-media] audio device unavailable")
        return None
    return subprocess.Popen([executable, "-q", "-D", "plughw:CARD=NX591J,DEV=0", str(wav)],
                            stdout=subprocess.DEVNULL)


def stop_audio(process):
    if process is None or process.poll() is not None:
        return
    try:
        process.wait(timeout=0.7)
        return
    except subprocess.TimeoutExpired:
        pass
    process.terminate()
    try:
        process.wait(timeout=0.3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=0.3)


def main():
    from nura_fb import Framebuffer
    clip = PanelClip() if (INTRO / "native.json").is_file() else IntroClip()
    fb = Framebuffer()
    playing = [None]
    def audio():
        try:
            playing[0] = start_audio(str(INTRO.parent / "nura-boot-audio.wav"))
        except OSError as exc:
            print("[nura-media] audio unavailable: %s" % exc)
    try:
        clip.play_timed(fb, audio=audio)
    finally:
        try:
            stop_audio(playing[0])
        finally:
            fb.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

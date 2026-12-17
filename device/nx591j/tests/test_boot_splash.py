#!/usr/bin/env python3
"""Splash NurArm: barra presa a etapas reais, assets e audio."""
import json
import os
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "v9", "src"))

falhas = []
def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)

from nura_splash import BootProgress  # noqa: E402

# barra nunca passa da etapa real
check("fracao etapa1", BootProgress.fraction_for_step(1) == 0.25)
check("fracao etapa4", BootProgress.fraction_for_step(4) == 1.0)
check("frame limitado etapa1",
      BootProgress.frame_index(9.9, 10.0, 8, 1, 80) < 20)
check("frame limitado etapa2",
      BootProgress.frame_index(9.9, 10.0, 8, 2, 80) < 40)
check("frame final etapa4",
      BootProgress.frame_index(9.9, 10.0, 8, 4, 80) == 79)
check("frame pelo tempo etapa4",
      BootProgress.frame_index(1.0, 10.0, 8, 4, 80) == 8)

# assets do video
splash = os.path.join(ROOT, "assets", "splash")
meta = json.load(open(os.path.join(splash, "clip.json")))
check("clip 80 frames 8fps 10s",
      meta["fps"] == 8 and meta["duration"] == 10.0
      and len(meta["frames"]) == 80)
check("frames presentes",
      all(os.path.isfile(os.path.join(splash, f)) for f in meta["frames"]))
total = sum(os.path.getsize(os.path.join(splash, f)) for f in meta["frames"])
check("frames otimizados <12MB", total < 12_000_000, "%d bytes" % total)
import base64 as _b64
check("frame b64 decodifica PNG",
      _b64.b64decode(open(os.path.join(splash, meta["frames"][0]), "rb").read())[:8]
      == b"\x89PNG\r\n\x1a\n")

wall = os.path.join(ROOT, "assets", "wallpaper", "nurarm-wallpaper.png.b64")
check("wallpaper NurArm presente", os.path.isfile(wall)
      and _b64.b64decode(open(wall, "rb").read())[:8] == b"\x89PNG\r\n\x1a\n")

audio = os.path.join(ROOT, "assets", "nura-boot-audio.wav.b64")
import io as _io
with wave.open(_io.BytesIO(_b64.b64decode(open(audio, "rb").read()))) as w:
    check("audio wav 10s mono",
          w.getnchannels() == 1 and 9 < w.getnframes() / w.getframerate() < 11)

# BootProgress completo com intro curta e fb falso
import cairo  # noqa: E402
with tempfile.TemporaryDirectory() as d:
    names = []
    for i in range(4):
        name = "frame_%04d.png" % i
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 320, 180)
        ctx = cairo.Context(surf)
        ctx.set_source_rgb(0.02, 0.1, 0.16)
        ctx.paint()
        surf.write_to_png(os.path.join(d, name))
        names.append(name)
    json.dump({"version": 1, "duration": 0.5, "fps": 8, "frames": names},
              open(os.path.join(d, "clip.json"), "w"))

    class FakeFB:
        def __init__(self):
            self.presents = 0
        def present(self, surface, rotation=0):
            self.presents += 1

    bp = BootProgress(intro_dir=d, audio=False)
    fb = FakeFB()
    for step in (1, 2, 3):
        bp(fb, step)
    bp(fb, 4)
    bp.finish(fb)
    desktop = cairo.ImageSurface(cairo.FORMAT_RGB24, 1920, 1080)
    bp.reveal(fb, desktop)
    check("bootprogress apresenta e revela", fb.presents >= 3,
          "%d presents" % fb.presents)
    try:
        bp(fb, 9)
        check("etapa invalida recusada", False)
    except ValueError:
        check("etapa invalida recusada", True)

print("FALHAS:", falhas)
sys.exit(1 if falhas else 0)

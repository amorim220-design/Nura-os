#!/usr/bin/env python3
"""Papel de parede NurArm: asset, busca .b64 e prioridade sobre legado."""
import base64
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
falhas = []


def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


asset = os.path.join(ROOT, "assets", "wallpaper", "nurarm-wallpaper.png.b64")
check("asset NurArm presente", os.path.isfile(asset))
raw = base64.b64decode(open(asset, "rb").read())
check("asset e PNG", raw[:8] == b"\x89PNG\r\n\x1a\n")
check("asset otimizado (<400 KB)", len(raw) < 400_000)
check("legado neon removido do repo", not os.path.exists(
    os.path.join(ROOT, "assets", "wallpaper", "neon-reference.png.b64")))

try:
    import cairo  # noqa: F401
except ImportError:
    import types
    stub = types.ModuleType("cairo")
    stub.Error = Exception
    sys.modules["cairo"] = stub

for arvore in ("src", "v9/src"):
    sys.path.insert(0, os.path.join(ROOT, arvore))
    for mod in list(sys.modules):
        if mod.startswith("nura_"):
            del sys.modules[mod]
    import nura_shell
    check("%s busca acha NurArm .b64" % arvore,
          nura_shell.WALLPAPER.endswith("nurarm-wallpaper.png")
          and os.path.isfile(nura_shell.WALLPAPER + ".b64"))
    check("%s tem paint_wallpaper" % arvore,
          hasattr(nura_shell.NuraShell, "paint_wallpaper")
          or hasattr(nura_shell.NuraShell, "paint_neon_wallpaper"))
    sys.path.pop(0)

inst = open(os.path.join(ROOT, "packaging", "install-nura.sh")).read()
check("instalador remove PNG antigo", "neon-reference.png" in inst
      and "rm -f" in inst)

print("FAILURES:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

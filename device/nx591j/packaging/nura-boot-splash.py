#!/usr/bin/env python3
"""NurArm OS — splash cedo da inicializacao limpa.

Pinta o primeiro quadro da intro NurArm direto no framebuffer,
antes do shell subir, para a tela sair das letrinhas do kernel
(console quieto, ver docs/INICIALIZACAO-LIMPA.md) direto para a
identidade NurArm. O shell continua a animacao com a barra presa
as etapas reais (--boot-progress); aqui e so o primeiro quadro,
sem barra e sem percentual inventado.

Fail-safe absoluto: qualquer erro (sem framebuffer, sem cairo,
sem frames) registra no journal e sai com 0. Splash nunca trava
nem atrasa o boot alem do desenho de um quadro.
"""

import os
import sys

SRC_DIRS = ("/usr/share/nura/src",)


def _preparar_path():
    for d in SRC_DIRS:
        if os.path.isdir(d) and d not in sys.path:
            sys.path.insert(0, d)
    # arvore do repo (testes): ../v9/src a partir de packaging/
    aqui = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.join(aqui, "..", "v9", "src")
    repo = os.path.normpath(repo)
    if os.path.isdir(repo) and repo not in sys.path:
        sys.path.insert(0, repo)


def primeiro_quadro():
    """Surface do primeiro quadro da intro (ou procedural)."""
    _preparar_path()
    try:
        from nura_boot_media import IntroClip, INTRO
        clip = IntroClip(INTRO)
        if clip.draw_frame(0):
            return clip.surface
    except Exception:
        pass
    from nura_splash import Splash
    splash = Splash()
    if splash.has_frames() and splash.draw_frame(0):
        return splash.surface
    splash.draw_procedural(3.5)
    return splash.surface


def pintar(fb_path="/dev/fb0"):
    _preparar_path()
    from nura_fb import Framebuffer
    surface = primeiro_quadro()
    fb = Framebuffer(fb_path)
    try:
        fb.present(surface, rotation=90)
    finally:
        fb.close()
    return True


def main(argv):
    if "--check" in argv:
        # So prova que o quadro desenha; nao toca framebuffer.
        surface = primeiro_quadro()
        print("[nura-boot-splash] quadro ok %dx%d"
              % (surface.get_width(), surface.get_height()))
        return 0
    try:
        pintar()
    except Exception as exc:  # splash nunca trava o boot
        print("[nura-boot-splash] indisponivel: %s" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

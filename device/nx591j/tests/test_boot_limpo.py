#!/usr/bin/env python3
"""Inicializacao limpa: console quieto + splash cedo fail-safe."""
import importlib.util
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
NX = os.path.join(ROOT, "device", "nx591j")
falhas = []


def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


def ler(*partes):
    with open(os.path.join(*partes), encoding="utf-8") as fh:
        return fh.read()


doc = ler(ROOT, "docs", "INICIALIZACAO-LIMPA.md")
for param in ("quiet", "loglevel=3", "systemd.show_status=false",
              "rd.systemd.show_status=false",
              "vt.global_cursor_default=0", "logo.nologo"):
    check("cmdline documenta %s" % param, param in doc)
check("logo bootloader honesta", "bootloader" in doc and "fica" in doc)
check("recuperacao documentada", "loglevel=7" in doc)

unit = ler(NX, "packaging", "nura-boot-splash.service")
check("unidade antes do shell", "Before=nura-shell.service" in unit)
check("unidade cedo sysinit", "WantedBy=sysinit.target" in unit
      and "DefaultDependencies=no" in unit)
check("unidade como dev video", "User=dev" in unit
      and "SupplementaryGroups=video" in unit)
check("unidade sem root", "User=root" not in unit)

initd = ler(NX, "packaging", "nura-boot-splash.initd")
check("initd antes do shell", "before nura-shell" in initd)

inst = ler(NX, "packaging", "install-nura.sh")
for nome in ("nura-boot-splash.py", "nura-boot-splash.service",
             "nura-boot-splash.initd"):
    check("instalador conhece %s" % nome, inst.count(nome) >= 2)

spec = importlib.util.spec_from_file_location(
    "nura_boot_splash", os.path.join(NX, "packaging", "nura-boot-splash.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
try:
    import cairo  # noqa: F401
    check("quadro desenha sem fb", mod.main(["--check"]) == 0)
except ImportError:
    print("SKIP quadro desenha sem fb (cairo ausente neste ambiente)")
check("fail-safe sem fb sai 0",
      mod.main([]) == 0)  # /dev/fb0 ausente/ilegivel aqui: nunca trava

print("FALHAS: %d" % len(falhas))
sys.exit(1 if falhas else 0)

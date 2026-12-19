#!/usr/bin/env python3
"""Glamor+toque: estrutura da config Xorg e do instalador.

Regressoes fisicas de 17/12/2026 que isto trava:
- InputClass sem hotplug/udev: toque nunca casava;
- InputDevice explicito sem referencia no ServerLayout: toque
  declarado e nunca ligado (desktop X11 le toque via Xorg:
  input_device=/dev/null, reader=backend);
- glamor habilitado por padrao/persistente sem validacao fisica
  (travamento + bootloop na mesma tarde, rollback CANDS).
Tudo simulado/estrutural: nada aqui prova toque no aparelho.
"""
import os
import re
import subprocess

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
PKG = os.path.join(ROOT, "device/nx591j/packaging")
CONF = os.path.join(PKG, "nura-xorg-glamor.conf")

CHECKS = 0


def check(nome, cond):
    global CHECKS
    CHECKS += 1
    assert cond, nome
    print("[ OK ]", nome)


def secoes(texto):
    """[(tipo, corpo_sem_comentarios)] de um xorg.conf simples."""
    out = []
    for m in re.finditer(
            r'Section\s+"(\w+)"(.*?)^EndSection', texto,
            re.M | re.S):
        corpo = "\n".join(
            l for l in m.group(2).splitlines()
            if not l.strip().startswith("#"))
        out.append((m.group(1), corpo))
    return out


def opcao(corpo, nome):
    m = re.search(r'Option\s+"%s"\s+"([^"]*)"' % re.escape(nome), corpo)
    return m.group(1) if m else None


def identificador(corpo):
    m = re.search(r'Identifier\s+"([^"]*)"', corpo)
    return m.group(1) if m else None


conf = open(CONF).read()
secs = secoes(conf)
por_tipo = {}
for tipo, corpo in secs:
    por_tipo.setdefault(tipo, []).append(corpo)

check("sem InputClass (hotplug/udev nao existe nesta build)",
      "InputClass" not in por_tipo
      and not re.search(r'Section\s+"InputClass"', conf))

layout = por_tipo.get("ServerLayout", [])
check("exatamente um ServerLayout", len(layout) == 1)
check("ServerLayout referencia Touch0 como CorePointer",
      bool(layout) and re.search(
          r'InputDevice\s+"Touch0"\s+"CorePointer"', layout[0]))
check("ServerLayout referencia Screen0",
      bool(layout) and re.search(r'Screen\s+0\s+"Screen0"', layout[0]))

flags = por_tipo.get("ServerFlags", [])
check("AutoAddDevices false nos ServerFlags",
      len(flags) == 1 and opcao(flags[0], "AutoAddDevices") == "false")
check("AllowEmptyInput: sem procurar teclado kbd ausente",
      len(flags) == 1 and opcao(flags[0], "AllowEmptyInput") == "true")
modulos = por_tipo.get("Module", [])
check("modulo kbd desabilitado (ausente na build, sem spam)",
      len(modulos) == 1 and 'Disable "kbd"' in modulos[0])

toque = por_tipo.get("InputDevice", [])
check("exatamente um InputDevice", len(toque) == 1)
check("InputDevice e o Touch0 do layout",
      bool(toque) and identificador(toque[0]) == "Touch0")
check("toque evdev em /dev/input/event3",
      bool(toque)
      and re.search(r'Driver\s+"evdev"', toque[0])
      and opcao(toque[0], "Device") == "/dev/input/event3")
check("toque SwapAxes + InvertY (paisagem rotacionada)",
      bool(toque) and opcao(toque[0], "SwapAxes") == "true"
      and opcao(toque[0], "InvertY") == "true")

dev = por_tipo.get("Device", [])
check("Device modesetting + glamor + DRI 3",
      len(dev) == 1 and identificador(dev[0]) == "Device0"
      and re.search(r'Driver\s+"modesetting"', dev[0])
      and opcao(dev[0], "AccelMethod") == "glamor"
      and opcao(dev[0], "DRI") == "3")

mon = por_tipo.get("Monitor", [])
check("Monitor Rotate right",
      len(mon) == 1 and identificador(mon[0]) == "Monitor0"
      and opcao(mon[0], "Rotate") == "right")

tela = por_tipo.get("Screen", [])
check("Screen0 liga Device0 + Monitor0",
      len(tela) == 1 and identificador(tela[0]) == "Screen0"
      and re.search(r'Device\s+"Device0"', tela[0])
      and re.search(r'Monitor\s+"Monitor0"', tela[0]))

check("config declara estado inerte/nao habilitado",
      "INERTE" in conf and "NAO e habilitada por" in conf
      and "validacao fisica" in conf)

desktop = open(os.path.join(
    ROOT, "device/nx591j/v9/desktop/desktop.py")).read()
check("desktop X11 recebe toque via Xorg (input /dev/null)",
      'kwargs["input_device"] = "/dev/null"' in desktop
      and "self.reader = backend" in desktop)

inst = open(os.path.join(PKG, "install-nura.sh")).read()
check("origem conferida inclui a config glamor",
      "packaging/nura-xorg-glamor.conf" in inst
      and "ERRO: origem incompleta" in inst)
check("drivers evdev+modesetting listados no apk (dry-run e real)",
      inst.count("apk add --no-cache xf86-input-evdev "
                 "xf86-video-modesetting") >= 2)
check("config instalada inerte em $DEST/xorg (dry-run e real)",
      inst.count('"$DEST/xorg/nura-xorg-glamor.conf"') >= 3)
check("instalador nao habilita glamor (sem dir automatico do Xorg)",
      "/etc/X11" not in inst and "xorg.conf.d" not in inst
      and "systemctl enable" not in inst.split("glamor")[0][-200:]
      and not re.search(r"enable[^\n]*glamor", inst))
check("falha de driver e aviso alto, nao derruba o desktop",
      "GLAMOR_DRIVER_OK=0" in inst and "NAO pronta" in inst)
check("verificacao final cobra a config instalada",
      inst.count('"$DEST/xorg/nura-xorg-glamor.conf"') >= 4)

r = subprocess.run(
    ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
    capture_output=True, text=True, timeout=30)
check("dry-run sai 0 e anuncia glamor inerte nao habilitado",
      r.returncode == 0 and "glamor+toque" in r.stdout
      and "INERTE" in r.stdout and "NAO habilitado" in r.stdout
      and "xf86-input-evdev" in r.stdout
      and "xf86-video-modesetting" in r.stdout)

somas = open(os.path.join(ROOT, "docs/SHA256SUMS")).read()
check("SHA256SUMS cobre config glamor e instalador",
      "device/nx591j/packaging/nura-xorg-glamor.conf" in somas
      and "device/nx591j/packaging/install-nura.sh" in somas)

print("TODOS OS TESTES PASSARAM (%d checks)" % CHECKS)

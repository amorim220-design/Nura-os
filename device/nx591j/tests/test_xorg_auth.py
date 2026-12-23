#!/usr/bin/env python3
"""A4: cookie de sessao do Xorg — geracao, permissoes, rotacao,
fallback e ambiente dos clientes, tudo simulado."""
import importlib.util
import os
import stat
import struct
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
HELPER = os.path.join(ROOT, "device/nx591j/packaging/nura-xauth.py")
spec = importlib.util.spec_from_file_location("nura_xauth", HELPER)
xauth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xauth)

CHECKS = 0


def check(nome, cond):
    global CHECKS
    CHECKS += 1
    assert cond, nome
    print("[ OK ]", nome)


def parse(data):
    family, = struct.unpack(">H", data[:2])
    pos = 2
    fields = []
    for _ in range(4):
        size, = struct.unpack(">H", data[pos:pos + 2])
        pos += 2
        fields.append(data[pos:pos + size])
        pos += size
    assert pos == len(data)
    return family, fields


with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "run", "xauthority")
    xauth.generate(path)
    check("arquivo criado 0600",
          stat.S_IMODE(os.stat(path).st_mode) == 0o600)
    family, fields = parse(open(path, "rb").read())
    check("family wild + display 0 + MIT-MAGIC-COOKIE-1",
          family == 65535 and fields[1] == b"0"
          and fields[2] == b"MIT-MAGIC-COOKIE-1")
    check("cookie de 16 bytes", len(fields[3]) == 16)
    primeiro = fields[3]
    xauth.generate(path)
    _, fields2 = parse(open(path, "rb").read())
    check("rotacao: cookie novo a cada geracao", fields2[3] != primeiro)
    check("permissao mantida apos rotacao",
          stat.S_IMODE(os.stat(path).st_mode) == 0o600)
    link = os.path.join(tmp, "link")
    os.symlink(path, link)
    try:
        xauth.generate(link)
        check("symlink recusado", False)
    except OSError:
        check("symlink recusado", True)
    try:
        xauth.cookie_record(b"curto")
        check("cookie curto recusado", False)
    except ValueError:
        check("cookie curto recusado", True)
    # CANDW: restart so da sessao com X vivo nao rotaciona
    vivo = open(path, "rb").read()
    xauth.ensure(path, alive=True)
    check("X vivo: cookie estavel (ensure nao rotaciona)",
          open(path, "rb").read() == vivo)
    xauth.ensure(path, alive=False)
    check("X novo: cookie rotaciona",
          open(path, "rb").read() != vivo)
    check("read_cookie le o cookie valido",
          xauth.read_cookie(path) is not None
          and len(xauth.read_cookie(path)) == 16)

wrapper = open(os.path.join(
    ROOT, "device/nx591j/packaging/nura-xorg")).read()
execs = [l for l in wrapper.splitlines() if l.strip().startswith("exec ")]
check("wrapper usa -auth e -nolisten tcp, sem -ac",
      any("-auth" in l for l in execs)
      and all("-nolisten tcp" in l and " -ac" not in l for l in execs))
check("fallback do wrapper e logado, nao silencioso",
      "AVISO" in wrapper and ">&2" in wrapper)

for unidade in ("nura-shell.service", "nura-wake.service"):
    texto = open(os.path.join(
        ROOT, "device/nx591j/packaging", unidade)).read()
    check("%s recebe XAUTHORITY" % unidade,
          "Environment=XAUTHORITY=/run/nura/xauthority" in texto)

desktop = open(os.path.join(
    ROOT, "device/nx591j/v9/desktop/desktop.py")).read()
check("ambiente minimo do Chromium preserva XAUTHORITY",
      '"XAUTHORITY"' in desktop)

vm = open(os.path.join(ROOT, "device/nx591j/vm/build-qemu.sh")).read()
check("VM sem -ac, com -auth", "-nolisten tcp -ac" not in vm and "-auth" in vm)

# --- Wrapper funcional: espera do toque no boot + -ac descartado ---
# Xorg e helper falsos; o wrapper faz exec no Xorg falso, que ecoa
# os argumentos recebidos. Toque "pronto" = /dev/null (no de
# caractere abrivel); toque atrasado = symlink que passa a apontar
# para /dev/null depois de um atraso (corrida do boot da CANDU).
import subprocess
import threading
import time

WRAPPER = os.path.join(ROOT, "device/nx591j/packaging/nura-xorg")


def roda_wrapper(tmp, args, toque, espera, helper_ok=True):
    xorg = os.path.join(tmp, "Xorg-falso")
    with open(xorg, "w") as f:
        f.write('#!/bin/sh\necho "XORG-ARGS: $@"\n')
    os.chmod(xorg, 0o755)
    helper = os.path.join(tmp, "xauth-falso.py")
    with open(helper, "w") as f:
        f.write("import sys\nsys.exit(%d)\n" % (0 if helper_ok else 1))
    env = dict(os.environ)
    env.update({
        "NURA_XORG_BIN": xorg,
        "NURA_XAUTH_HELPER": helper,
        "NURA_XAUTHORITY": os.path.join(tmp, "xauthority"),
        "NURA_TOUCH_DEVICE": toque,
        "NURA_TOUCH_WAIT_SECS": str(espera),
    })
    inicio = time.monotonic()
    r = subprocess.run(["/bin/sh", WRAPPER] + args, env=env,
                       capture_output=True, text=True, timeout=20)
    return r, time.monotonic() - inicio


with tempfile.TemporaryDirectory() as tmp:
    r, dt = roda_wrapper(
        tmp, [":0", "-ac", "-config", "/tmp/x.conf",
              "-auth", "/tmp/alheio"], "/dev/null", 5)
    check("toque pronto: sobe sem esperar", dt < 2)
    check("-ac do chamador descartado, cookie do wrapper vale",
          " -ac" not in r.stdout and "/tmp/alheio" not in r.stdout
          and "-auth %s" % os.path.join(tmp, "xauthority") in r.stdout
          and "-nolisten tcp" in r.stdout
          and ":0 -config /tmp/x.conf" in r.stdout
          and "descartado" in r.stderr)

with tempfile.TemporaryDirectory() as tmp:
    toque = os.path.join(tmp, "event3")
    threading.Timer(0.4, lambda: os.symlink("/dev/null", toque)).start()
    r, dt = roda_wrapper(tmp, [":0"], toque, 5)
    check("toque atrasado: espera o event3 e depois sobe",
          dt >= 0.35 and "XORG-ARGS:" in r.stdout
          and "pronto apos" in r.stderr)

with tempfile.TemporaryDirectory() as tmp:
    r, dt = roda_wrapper(tmp, [":0"], os.path.join(tmp, "event3"), 1)
    check("toque nunca chega: timeout avisa e Xorg sobe mesmo assim",
          0.95 <= dt < 4 and "XORG-ARGS:" in r.stdout
          and "nao ficou pronto" in r.stderr)

with tempfile.TemporaryDirectory() as tmp:
    r, dt = roda_wrapper(tmp, [":0", "-ac"], "/dev/null", 5,
                         helper_ok=False)
    check("cookie falha: fallback sem -auth e sem -ac, com aviso",
          "-auth" not in r.stdout and " -ac" not in r.stdout
          and "fallback A4" in r.stderr)

with tempfile.TemporaryDirectory() as tmp:
    r, dt = roda_wrapper(tmp, [":0"], "", 5)
    check("espera desligada (device vazio): sobe direto",
          dt < 2 and "XORG-ARGS:" in r.stdout)

shell_unit = open(os.path.join(
    ROOT, "device/nx591j/packaging/nura-shell.service")).read()
check("shell nao rotaciona cookie com X vivo (--keep-if-alive)",
      "--keep-if-alive" in shell_unit)
check("timeout padrao 10s com teto de 30s no wrapper",
      "NURA_TOUCH_WAIT_SECS:-10" in wrapper
      and '"$TOUCH_WAIT_SECS" -gt 30' in wrapper
      and "/dev/input/event3" in wrapper)

check("DRI: wrapper concede video 0660 em card/renderD no boot",
      'DRI_DIR="${NURA_DRI_DIR:-/dev/dri}"' in wrapper
      and '"$DRI_DIR"/card*' in wrapper
      and '"$DRI_DIR"/renderD*' in wrapper
      and 'chgrp video "$no"' in wrapper
      and 'chmod 0660 "$no"' in wrapper)

print("TODOS OS TESTES PASSARAM (%d checks)" % CHECKS)

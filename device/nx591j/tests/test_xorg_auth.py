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

print("TODOS OS TESTES PASSARAM (%d checks)" % CHECKS)

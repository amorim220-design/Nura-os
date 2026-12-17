#!/usr/bin/env python3
"""A4: cookie de sessao do Xorg (MIT-MAGIC-COOKIE-1).

Gera um arquivo xauth novo a cada sessao, 0600, dono dev, em
diretorio de runtime. O Xorg sobe com -auth <arquivo> (ver
nura-xorg) e os clientes legitimos recebem XAUTHORITY apontando
para ele; qualquer outro processo local sem o cookie e recusado
pelo servidor X. Sem cookie, sem display: capturar tela ou
injetar entrada deixa de ser aberto a qualquer processo local.

Formato xauth (big-endian): family, address, number, name, data,
cada campo prefixado pelo comprimento em 2 bytes. FamilyWild
(65535) casa com o display local sem depender do hostname.
"""
import argparse
import os
import pwd
import secrets
import struct
import sys

FAMILY_WILD = 65535
COOKIE_NAME = b"MIT-MAGIC-COOKIE-1"
DEFAULT_PATH = "/run/nura/xauthority"


def _field(data):
    return struct.pack(">H", len(data)) + data


def cookie_record(cookie, display="0"):
    if len(cookie) != 16:
        raise ValueError("cookie MIT-MAGIC-COOKIE-1 tem 16 bytes")
    return b"".join((
        struct.pack(">H", FAMILY_WILD),
        _field(b""),
        _field(str(display).encode("ascii")),
        _field(COOKIE_NAME),
        _field(cookie),
    ))


def generate(path=DEFAULT_PATH, display="0", owner=None, cookie=None):
    """Cria o arquivo xauth atomicamente, 0600, rotacionando o cookie.

    Recusa symlink no destino e diretorio pai inexistente; quem
    chama decide o fallback (o wrapper do Xorg registra e sobe sem
    -auth para nao quebrar o boot, ver docs/XORG-AUTENTICACAO.md).
    """
    parent = os.path.dirname(path) or "."
    if os.path.islink(path):
        raise OSError("destino e symlink, recusado: %s" % path)
    os.makedirs(parent, mode=0o755, exist_ok=True)
    if cookie is None:
        cookie = secrets.token_bytes(16)
    record = cookie_record(cookie, display)
    tmp = "%s.tmp%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, record)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    if owner:
        pw = pwd.getpwnam(owner)
        os.chown(tmp, pw.pw_uid, pw.pw_gid)
    os.replace(tmp, path)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--path", default=DEFAULT_PATH)
    ap.add_argument("--display", default="0")
    ap.add_argument("--owner", default=None,
                    help="usuario dono do arquivo (ex.: dev)")
    args = ap.parse_args(argv)
    try:
        print(generate(args.path, args.display, args.owner))
    except Exception as exc:  # fallback e decisao de quem chama
        print("nura-xauth: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

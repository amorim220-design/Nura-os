#!/usr/bin/env python3
"""A4: cookie de sessao do Xorg (MIT-MAGIC-COOKIE-1).

Gera um arquivo xauth novo a cada sessao do X, 0600, dono dev, em
diretorio de runtime. Quem rotaciona e quem sobe um X novo (o
wrapper nura-xorg); restart so da sessao/desktop com o X vivo NAO
rotaciona (--keep-if-alive, usado pelo ExecStartPre do shell):
o servidor continua esperando o cookie antigo e trocar o arquivo
deixava wake/captura/clientes com um cookie que o X recusa
(CANDW 19/12/2026). O Xorg sobe com -auth <arquivo> (ver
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
    if owner:
        # /run/nura legivel/atravessavel por dev, nao por todos.
        try:
            os.chown(parent, -1, pwd.getpwnam(owner).pw_gid)
            os.chmod(parent, 0o750)
        except OSError:
            pass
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


def read_cookie(path, display="0"):
    """Cookie MIT-MAGIC-COOKIE-1 valido do arquivo, ou None."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(65536)
    except OSError:
        return None
    pos = 0
    while pos + 2 <= len(data):
        pos += 2  # family
        fields = []
        for _ in range(4):
            if pos + 2 > len(data):
                return None
            size, = struct.unpack(">H", data[pos:pos + 2])
            pos += 2
            if pos + size > len(data):
                return None
            fields.append(data[pos:pos + size])
            pos += size
        _addr, number, name, cookie = fields
        if (name == COOKIE_NAME and len(cookie) == 16
                and number == str(display).encode("ascii")):
            return cookie
    return None


def x_server_alive(display="0", lock_dir="/tmp", proc_root="/proc"):
    """X do display vivo? Lock /tmp/.X<n>-lock + pid Xorg em /proc.

    Socket sozinho nao prova (sobra apos crash); pid do lock com
    cmdline de Xorg/X prova. Sem lock legivel, False: rotacionar
    e o comportamento antigo e seguro para um X novo.
    """
    try:
        with open(os.path.join(lock_dir, ".X%s-lock" % display)) as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        return False
    try:
        with open(os.path.join(proc_root, str(pid), "cmdline"),
                  "rb") as fh:
            argv0 = fh.read().split(b"\0")[0]
    except OSError:
        return False
    base = os.path.basename(argv0.decode("utf-8", "replace"))
    return base in ("Xorg", "X", "Xwayland") or base.startswith("Xorg")


def ensure(path=DEFAULT_PATH, display="0", owner=None, alive=None):
    """Cookie estavel enquanto o X vive; novo quando o X e novo.

    Com X vivo e cookie valido no arquivo, mantem o mesmo cookie
    (so reacerta modo/dono). Sem X vivo, ou sem cookie valido,
    gera um novo como generate().
    """
    if alive is None:
        alive = x_server_alive(display)
    if alive and not os.path.islink(path) \
            and read_cookie(path, display) is not None:
        os.chmod(path, 0o600)
        if owner:
            pw = pwd.getpwnam(owner)
            os.chown(path, pw.pw_uid, pw.pw_gid)
        return path
    return generate(path, display, owner)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--path", default=DEFAULT_PATH)
    ap.add_argument("--display", default="0")
    ap.add_argument("--owner", default=None,
                    help="usuario dono do arquivo (ex.: dev)")
    ap.add_argument("--keep-if-alive", action="store_true",
                    help="nao rotaciona se o X do display estiver vivo "
                         "(restart so da sessao/desktop)")
    args = ap.parse_args(argv)
    try:
        if args.keep_if_alive:
            print(ensure(args.path, args.display, args.owner))
        else:
            print(generate(args.path, args.display, args.owner))
    except Exception as exc:  # fallback e decisao de quem chama
        print("nura-xauth: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

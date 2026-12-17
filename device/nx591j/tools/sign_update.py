#!/usr/bin/env python3
"""NurArm OS - assinar uma atualizacao (lado do dono, fora do aparelho).

A chave privada fica FORA do repositorio e fora do aparelho, num
arquivo 0600 do dono. Este script recusa gerar/usar chave privada
dentro da arvore do repositorio.

Uso:
  sign_update.py --genkey CAMINHO_PRIVADA CAMINHO_PUBLICA
  sign_update.py --key CAMINHO_PRIVADA --version N RAIZ_DA_ARVORE

--genkey cria o par Ed25519 (privada = semente de 32 bytes em
base64, 0600; publica = 32 bytes em base64). A publica vai para o
aparelho em /etc/nura/update-signing.pub (pinada) e pode ser
versionada em packaging/update-signing.pub.

Assinar gera RAIZ/docs/UPDATE-MANIFEST + .sig amarrando a versao e
o SHA-256 de RAIZ/docs/SHA256SUMS. Rode depois de regenerar o
SHA256SUMS; qualquer mudanca posterior invalida a assinatura.
"""
import argparse
import base64
import hashlib
import os
import secrets
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "packaging"))
from importlib import util as _util  # noqa: E402

_spec = _util.spec_from_file_location(
    "nura_verify_update",
    os.path.join(os.path.dirname(__file__), "..", "packaging",
                 "nura-verify-update.py"))
_verify = _util.module_from_spec(_spec)
_spec.loader.exec_module(_verify)
_Q, _L, _B, _edwards, _scalarmult = (
    _verify._Q, _verify._L, _verify._B, _verify._edwards,
    _verify._scalarmult)


def _encode_point(p):
    x, y = p
    bits = y | ((x & 1) << 255)
    return bits.to_bytes(32, "little")


def _clamp(h):
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= (1 << 254)
    return a


def public_from_seed(seed):
    h = hashlib.sha512(seed).digest()
    return _encode_point(_scalarmult(_B, _clamp(h)))


def sign(seed, message):
    h = hashlib.sha512(seed).digest()
    a = _clamp(h)
    public = _encode_point(_scalarmult(_B, a))
    r = int.from_bytes(
        hashlib.sha512(h[32:] + message).digest(), "little") % _L
    r_point = _encode_point(_scalarmult(_B, r))
    k = int.from_bytes(hashlib.sha512(
        r_point + public + message).digest(), "little")
    s = (r + k * a) % _L
    return r_point + s.to_bytes(32, "little")


def _inside_repo(path):
    repo = os.path.abspath(os.path.join(
        os.path.dirname(__file__), "..", "..", ".."))
    return os.path.abspath(path).startswith(repo + os.sep)


def _write(path, data, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--genkey", nargs=2, metavar=("PRIVADA", "PUBLICA"))
    ap.add_argument("--key")
    ap.add_argument("--version", type=int)
    ap.add_argument("root", nargs="?")
    args = ap.parse_args(argv)

    if args.genkey:
        priv, pub = args.genkey
        if _inside_repo(priv):
            print("ERRO: chave privada nunca dentro do repositorio",
                  file=sys.stderr)
            return 1
        seed = secrets.token_bytes(32)
        _write(priv, base64.b64encode(seed) + b"\n", 0o600)
        _write(pub, base64.b64encode(public_from_seed(seed)) + b"\n", 0o644)
        print("par criado. Privada (0600, fora do repo): %s" % priv)
        print("Publica (pinar em /etc/nura/update-signing.pub): %s" % pub)
        return 0

    if not (args.key and args.version and args.root):
        ap.print_usage(sys.stderr)
        return 2
    if _inside_repo(args.key):
        print("ERRO: chave privada nunca dentro do repositorio",
              file=sys.stderr)
        return 1
    if args.version < 1:
        print("ERRO: versao deve ser inteiro >= 1", file=sys.stderr)
        return 1
    with open(args.key, "rb") as fh:
        seed = base64.b64decode(fh.read().strip(), validate=True)
    if len(seed) != 32:
        print("ERRO: chave privada invalida", file=sys.stderr)
        return 1
    sums = os.path.join(args.root, "docs", "SHA256SUMS")
    with open(sums, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    manifest = (
        "format: nurarm-update-manifest-v1\n"
        "version: %d\n"
        "sha256sums-sha256: %s\n" % (args.version, digest)).encode()
    manifest_path = os.path.join(args.root, "docs", "UPDATE-MANIFEST")
    with open(manifest_path, "wb") as fh:
        fh.write(manifest)
    with open(manifest_path + ".sig", "wb") as fh:
        fh.write(base64.b64encode(sign(seed, manifest)) + b"\n")
    print("manifesto assinado: versao %d -> %s" % (args.version,
                                                   manifest_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())

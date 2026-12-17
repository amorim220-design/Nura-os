#!/usr/bin/env python3
"""NurArm OS - verificacao de assinatura de atualizacao (etapa 2).

Verifica, sem nenhuma dependencia alem da biblioteca padrao:
  1. assinatura Ed25519 (RFC 8032) do manifesto de atualizacao,
     contra a chave publica pinada em /etc/nura/update-signing.pub;
  2. o manifesto amarra versao (inteiro monotonico) + SHA-256 do
     arquivo docs/SHA256SUMS da arvore em staging;
  3. anti-rollback: versao menor que a ultima instalada e recusada.

A chave privada NUNCA fica no repositorio nem no aparelho: quem
assina e o dono, fora do aparelho (tools/sign_update.py). Aqui so
existe verificacao com chave publica.

Uso (chamado pelo nura-update, como root, sem argumentos livres):
  nura-verify-update STAGING_DIR
Caminhos sobrescreviveis por ambiente SOMENTE para teste:
  NURA_UPDATE_PUBKEY, NURA_UPDATE_LAST_VERSION
Saida 0 = assinatura valida; != 0 = recusar a atualizacao.
"""
import base64
import hashlib
import os
import sys

# --- Ed25519 (RFC 8032), verificacao em Python puro -----------------
_Q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _Q - 2, _Q)) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)


def _xrecover(y):
    xx = (y * y - 1) * pow(_D * y * y + 1, _Q - 2, _Q) % _Q
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if x % 2 != 0:
        x = _Q - x
    return x


_BY = (4 * pow(5, _Q - 2, _Q)) % _Q
_BX = _xrecover(_BY)
_B = (_BX, _BY)


def _edwards(p, q):
    x1, y1 = p
    x2, y2 = q
    denom = pow(1 + _D * x1 * x2 * y1 * y2, _Q - 2, _Q)
    x3 = (x1 * y2 + x2 * y1) * denom % _Q
    denom = pow(1 - _D * x1 * x2 * y1 * y2, _Q - 2, _Q)
    y3 = (y1 * y2 + x1 * x2) * denom % _Q
    return x3, y3


def _scalarmult(p, e):
    if e == 0:
        return 0, 1
    q = _scalarmult(p, e // 2)
    q = _edwards(q, q)
    if e & 1:
        q = _edwards(q, p)
    return q


def _decode_int(s):
    return int.from_bytes(s, "little")


def _decode_point(s):
    if len(s) != 32:
        raise ValueError("ponto com tamanho invalido")
    y = _decode_int(s) & ((1 << 255) - 1)
    sign = (_decode_int(s) >> 255) & 1
    if y >= _Q:
        raise ValueError("y fora do campo")
    x = _xrecover(y)
    if x & 1 != sign:
        x = _Q - x
    # Confere que o ponto esta na curva: -x^2 + y^2 = 1 + d x^2 y^2
    if (-x * x + y * y - 1 - _D * x * x * y * y) % _Q != 0:
        raise ValueError("ponto fora da curva")
    return x, y


def ed25519_verify(public_key, message, signature):
    """True se a assinatura Ed25519 confere (RFC 8032, secao 5.1.7)."""
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        a = _decode_point(public_key)
        r_point = _decode_point(signature[:32])
    except ValueError:
        return False
    s = _decode_int(signature[32:])
    if s >= _L:
        return False
    h = _decode_int(hashlib.sha512(
        signature[:32] + public_key + message).digest())
    # [S]B == R + [H(R,A,M)]A
    return _scalarmult(_B, s) == _edwards(r_point, _scalarmult(a, h))


# --- Manifesto -------------------------------------------------------
def parse_manifest(text):
    fields = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError("linha de manifesto invalida: %r" % line)
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if key in fields:
            raise ValueError("campo repetido no manifesto: %s" % key)
        fields[key] = value
    if fields.get("format") != "nurarm-update-manifest-v1":
        raise ValueError("formato de manifesto desconhecido")
    version = int(fields["version"])  # ValueError se nao for inteiro
    if version < 1:
        raise ValueError("versao invalida")
    digest = fields["sha256sums-sha256"]
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("sha256sums-sha256 invalido")
    return version, digest


def fail(msg):
    print("ERRO: %s" % msg, file=sys.stderr)
    return 1


def main(argv):
    if len(argv) != 2:
        print("uso: nura-verify-update STAGING_DIR", file=sys.stderr)
        return 2
    staging = argv[1]
    pubkey_path = os.environ.get(
        "NURA_UPDATE_PUBKEY", "/etc/nura/update-signing.pub")
    last_path = os.environ.get(
        "NURA_UPDATE_LAST_VERSION", "/var/lib/nura/update/last-version")

    # Chave publica pinada: arquivo regular, sem symlink, base64 de
    # 32 bytes. Quem troca a chave e o dono, como root, fora daqui.
    if os.path.islink(pubkey_path) or not os.path.isfile(pubkey_path):
        return fail("chave publica de atualizacao ausente: %s" % pubkey_path)
    try:
        with open(pubkey_path, "rb") as fh:
            public_key = base64.b64decode(fh.read().strip(), validate=True)
    except Exception:
        return fail("chave publica de atualizacao ilegivel")
    if len(public_key) != 32:
        return fail("chave publica de atualizacao com tamanho invalido")

    manifest_path = os.path.join(staging, "docs", "UPDATE-MANIFEST")
    sig_path = manifest_path + ".sig"
    sums_path = os.path.join(staging, "docs", "SHA256SUMS")
    for path in (manifest_path, sig_path, sums_path):
        if os.path.islink(path) or not os.path.isfile(path):
            return fail("falta %s no staging; nada foi instalado" % path)
    with open(manifest_path, "rb") as fh:
        manifest = fh.read()
    try:
        with open(sig_path, "rb") as fh:
            signature = base64.b64decode(fh.read().strip(), validate=True)
    except Exception:
        return fail("assinatura ilegivel; nada foi instalado")
    if not ed25519_verify(public_key, manifest, signature):
        return fail("assinatura do manifesto NAO confere; nada foi instalado")
    try:
        version, digest = parse_manifest(manifest.decode("utf-8"))
    except Exception as exc:
        return fail("manifesto invalido (%s); nada foi instalado" % exc)
    with open(sums_path, "rb") as fh:
        actual = hashlib.sha256(fh.read()).hexdigest()
    if actual != digest:
        return fail("SHA256SUMS nao e o do manifesto assinado; "
                    "nada foi instalado")
    last = 0
    if os.path.isfile(last_path) and not os.path.islink(last_path):
        try:
            with open(last_path) as fh:
                last = int(fh.read().strip() or "0")
        except ValueError:
            return fail("registro de versao instalada corrompido")
    if version < last:
        return fail("versao %d menor que a instalada %d (rollback "
                    "recusado); nada foi instalado" % (version, last))
    print("[nura-verify-update] assinatura OK, versao %d" % version)
    # O nura-update grava a versao apos instalar com sucesso.
    print("NURA_UPDATE_VERSION=%d" % version)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

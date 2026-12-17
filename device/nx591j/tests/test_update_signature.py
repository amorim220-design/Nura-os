#!/usr/bin/env python3
"""Assinatura de atualizacao (etapa 2, docs/ADMIN-LOCAL.md).

Ed25519 RFC 8032, manifesto amarrando versao + hash do SHA256SUMS,
anti-rollback, fail closed sem chave e nenhuma chave privada no repo.
"""
import base64
import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
fails = []


def check(name, cond):
    print(("[ OK ] " if cond else "[FALHA] ") + name)
    if not cond:
        fails.append(name)


def load(name, rel):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify = load("nura_verify_update",
              "device/nx591j/packaging/nura-verify-update.py")
sign = load("sign_update", "device/nx591j/tools/sign_update.py")

# RFC 8032, TEST 1 (mensagem vazia) e TEST 2 (1 byte).
pk1 = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
sig1 = bytes.fromhex(
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
check("RFC8032 TEST1 verifica", verify.ed25519_verify(pk1, b"", sig1))
check("mensagem adulterada recusada",
      not verify.ed25519_verify(pk1, b"x", sig1))
check("assinatura truncada recusada",
      not verify.ed25519_verify(pk1, b"", sig1[:63]))
check("chave errada recusada",
      not verify.ed25519_verify(bytes(32), b"", sig1))

with tempfile.TemporaryDirectory() as td:
    staging = os.path.join(td, "staging")
    os.makedirs(os.path.join(staging, "docs"))
    sums = b"abc  device/nx591j/packaging/nura-update\n"
    with open(os.path.join(staging, "docs", "SHA256SUMS"), "wb") as fh:
        fh.write(sums)
    priv = os.path.join(td, "dono.key")
    pub = os.path.join(td, "dono.pub")
    r = subprocess.run(
        [sys.executable,
         os.path.join(ROOT, "device/nx591j/tools/sign_update.py"),
         "--genkey", priv, pub], capture_output=True, text=True)
    check("genkey fora do repo", r.returncode == 0
          and os.path.exists(priv) and os.path.exists(pub))
    check("privada nasce 0600",
          (os.stat(priv).st_mode & 0o777) == 0o600)
    r = subprocess.run(
        [sys.executable,
         os.path.join(ROOT, "device/nx591j/tools/sign_update.py"),
         "--genkey", os.path.join(ROOT, "chave.key"),
         os.path.join(td, "x.pub")], capture_output=True, text=True)
    check("genkey dentro do repo recusado", r.returncode != 0
          and not os.path.exists(os.path.join(ROOT, "chave.key")))

    def assinar(version):
        return subprocess.run(
            [sys.executable,
             os.path.join(ROOT, "device/nx591j/tools/sign_update.py"),
             "--key", priv, "--version", str(version), staging],
            capture_output=True, text=True)

    def verificar(last=""):
        last_path = os.path.join(td, "last-version")
        with open(last_path, "w") as fh:
            fh.write(last)
        env = dict(os.environ, NURA_UPDATE_PUBKEY=pub,
                   NURA_UPDATE_LAST_VERSION=last_path)
        return subprocess.run(
            [sys.executable,
             os.path.join(ROOT,
                          "device/nx591j/packaging/nura-verify-update.py"),
             staging], env=env, capture_output=True, text=True)

    check("assina versao 3", assinar(3).returncode == 0)
    r = verificar()
    check("manifesto assinado verifica e reporta versao",
          r.returncode == 0 and "NURA_UPDATE_VERSION=3" in r.stdout)
    check("mesma versao pode reinstalar (reparo)",
          verificar("3\n").returncode == 0)
    check("rollback para versao menor recusado",
          verificar("4\n").returncode != 0)
    with open(os.path.join(staging, "docs", "SHA256SUMS"), "ab") as fh:
        fh.write(b"adulterado\n")
    check("SHA256SUMS trocado apos assinar recusado",
          verificar().returncode != 0)
    with open(os.path.join(staging, "docs", "SHA256SUMS"), "wb") as fh:
        fh.write(sums)
    manifest = os.path.join(staging, "docs", "UPDATE-MANIFEST")
    with open(manifest, "rb") as fh:
        original = fh.read()
    with open(manifest, "wb") as fh:
        fh.write(original.replace(b"version: 3", b"version: 9"))
    check("manifesto adulterado recusado", verificar().returncode != 0)
    with open(manifest, "wb") as fh:
        fh.write(original)
    os.remove(manifest + ".sig")
    check("sem assinatura recusado", verificar().returncode != 0)

# Integracao no wrapper e no instalador (fronteiras, sem executar root).
wrap = open(os.path.join(
    ROOT, "device/nx591j/packaging/nura-update")).read()
check("wrapper verifica assinatura antes de instalar",
      wrap.index("/usr/bin/nura-verify-update \"$STAGING\"") < wrap.index('/bin/sh "$INSTALLER"'))
check("wrapper fail closed sem chave pinada",
      "allow-unsigned-update" in wrap and "Nada foi instalado" in wrap)
check("wrapper registra versao so apos instalar",
      wrap.index('/bin/sh "$INSTALLER"') < wrap.index("mv \"$LAST_VERSION.tmp\""))
inst = open(os.path.join(
    ROOT, "device/nx591j/packaging/install-nura.sh")).read()
check("instalador instala verificador e pina chave sem sobrescrever",
      "/usr/bin/nura-verify-update" in inst
      and "update-signing.pub" in inst
      and "mantida a pinada" in inst)
r = subprocess.run(
    ["sh", os.path.join(ROOT, "device/nx591j/packaging/install-nura.sh"),
     "--dry-run"], capture_output=True, text=True)
check("dry-run anuncia assinatura sem alterar",
      r.returncode == 0 and "update-signing.pub" in r.stdout
      and "nenhuma alteracao" in r.stdout)

# Nenhuma chave privada no repositorio: sem arquivo .key/.pem e sem
# cabecalho de chave privada nos arquivos versionados desta frente.
suspeitos = []
for base, _dirs, files in os.walk(os.path.join(ROOT, "device")):
    for name in files:
        if name.endswith((".key", ".pem")):
            suspeitos.append(os.path.join(base, name))
check("sem arquivo de chave privada em device/", not suspeitos)
for rel in ("device/nx591j/packaging/nura-verify-update.py",
            "device/nx591j/tools/sign_update.py",
            "device/nx591j/packaging/update-signing.pub.exemplo"):
    texto = open(os.path.join(ROOT, rel)).read()
    check("sem material privado em %s" % rel,
          "PRIVATE KEY" not in texto and "BEGIN" not in texto)

print("TODOS OS TESTES PASSARAM" if not fails else "FALHAS: %s" % fails)
sys.exit(1 if fails else 0)

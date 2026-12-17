#!/usr/bin/env python3
"""Regressao C1 da auditoria estatica de 16/12/2026.

O desktop empacotado (que contem terminal PTY real) nao pode rodar
como root. Verificacao estatica, sem aparelho: os arquivos de servico
precisam declarar o usuario comum do aparelho (dev, o mesmo do
nura-test e do sudoers de brilho), os grupos minimos e o hardening
adotado; o instalador precisa entregar o estado a esse usuario.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(HERE, "..", "packaging")

falhas = []


def check(nome, cond, detalhe=""):
    if cond:
        print("  [ OK ] %s" % nome)
    else:
        print("  [FALHA] %s %s" % (nome, detalhe))
        falhas.append(nome)


def ler(nome):
    with open(os.path.join(PKG, nome), encoding="utf-8") as f:
        return f.read()


def test_systemd():
    print("\n=== systemd: nura-shell.service ===")
    s = ler("nura-shell.service")
    m = re.search(r"^User=(\S+)", s, re.M)
    check("declara User= nao-root", bool(m) and m.group(1) not in
          ("root", "0"), repr(m.group(1) if m else None))
    check("usuario e o padrao do aparelho (dev)",
          bool(m) and m.group(1) == "dev")
    m = re.search(r"^SupplementaryGroups=(.+)$", s, re.M)
    grupos = set(m.group(1).split()) if m else set()
    check("grupos minimos video/input/audio",
          {"video", "input", "audio"} <= grupos, repr(grupos))
    check("sem grupos alem dos minimos",
          grupos <= {"video", "input", "audio"}, repr(grupos))
    check("ProtectSystem ativo", bool(re.search(r"^ProtectSystem=", s, re.M)))
    check("PrivateTmp ativo",
          bool(re.search(r"^PrivateTmp=true", s, re.M)))
    # NoNewPrivileges quebraria o sudo do helper de brilho: se um dia
    # entrar, precisa vir junto de outro caminho para o brilho.
    check("sem NoNewPrivileges (quebraria o sudo do brilho)",
          not re.search(r"^NoNewPrivileges=true", s, re.M))
    check("ExecStopPost de recuperacao roda como root (+)",
          bool(re.search(r"^ExecStopPost=\+", s, re.M)))


def test_openrc():
    print("\n=== OpenRC: nura-shell.initd ===")
    s = ler("nura-shell.initd")
    m = re.search(r'^command_user="([^":]+)', s, re.M)
    check("declara command_user nao-root", bool(m) and m.group(1) not in
          ("root", "0"), repr(m.group(1) if m else None))
    check("usuario e o padrao do aparelho (dev)",
          bool(m) and m.group(1) == "dev")


def test_instalador():
    print("\n=== instalador: dono do estado/configuracao ===")
    s = ler("install-nura.sh")
    check("estado (/var/lib/nura) entregue ao dev",
          'chown dev:dev "$STATE"' in s)
    check("configuracao (/etc/nura) legivel pelo dev, sem abrir p/ todos",
          'chown root:dev "$CONF"' in s and 'chmod 0750 "$CONF"' in s)
    check("instalador cria a conta dev se ela nao existir",
          "adduser -S -D -H -G dev dev" in s
          and s.index("adduser -S -D -H -G dev dev")
          < s.index('chown dev:dev "$STATE"'))
    check("sem chmod aberto (777/666) no instalador",
          not re.search(r"chmod\s+0?[0-9]*[2367][2367]\b", s))


if __name__ == "__main__":
    print("NurArm OS — regressao C1 (desktop sem rodar como root)")
    test_systemd()
    test_openrc()
    test_instalador()
    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    sys.exit(1 if falhas else 0)

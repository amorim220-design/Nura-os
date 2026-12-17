#!/usr/bin/env python3
"""Paridade src/ x v9/src/ (M24 da auditoria estatica de 16/12/2026).

Declaracao de fonte (ver tambem v9/README.md): `v9/src/` e a arvore
que roda no NX591J e a referencia para correcoes do aparelho;
`src/` e a arvore legada do prototipo/VM, ainda usada pelo instalador
generico e pela previa do CI -- nao foi apagada (decisao pendente do
Johnny). Enquanto as duas coexistirem:

- arquivos IDENTICOS tem que continuar byte a byte iguais: corrigiu
  um, corrija o outro na mesma mudanca (foi assim com nura_input.py
  no M23);
- arquivos DIVERGIDOS ja diferem de proposito; correcao num deles
  exige avaliar espelhar no outro (M21/M22 foram espelhados);
- arquivo novo em qualquer arvore precisa ser classificado aqui,
  senao este teste falha -- nada entra sem decisao explicita.
"""

import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
V9 = os.path.join(HERE, "..", "v9", "src")

IDENTICOS = [
    "nura_apps.py",
    "nura_assistant.py",
    "nura_explorer.py",
    "nura_filemgr.py",
    "nura_input.py",
    "nura_keyboard.py",
    "nura_recovery.py",
    "nura_terminal.py",
    "nura_theme.py",
]

DIVERGIDOS = [
    "nura_controlcenter.py",
    "nura_fb.py",
    "nura_gamehub.py",
    "nura_performance.py",
    "nura_shell.py",
    "nura_splash.py",
    "nura_start.py",
    "nura_sysinfo.py",
    "nura_ui.py",
    "nura_window.py",
]

SO_V9 = [
    "nura_boot_media.py",
    "nura_boot_native.py",
    "nura_charge.py",
]

SO_SRC = []

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


def digest(caminho):
    with open(caminho, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    print("NurArm OS — paridade src/ x v9/src/ (M24)")
    em_src = sorted(f for f in os.listdir(SRC) if f.endswith(".py"))
    em_v9 = sorted(f for f in os.listdir(V9) if f.endswith(".py"))

    esperado_src = sorted(IDENTICOS + DIVERGIDOS + SO_SRC)
    esperado_v9 = sorted(IDENTICOS + DIVERGIDOS + SO_V9)
    check("src/ so tem arquivos classificados", em_src == esperado_src,
          "sem classificar: %s" % sorted(set(em_src) ^ set(esperado_src)))
    check("v9/src/ so tem arquivos classificados", em_v9 == esperado_v9,
          "sem classificar: %s" % sorted(set(em_v9) ^ set(esperado_v9)))

    for nome in IDENTICOS:
        igual = digest(os.path.join(SRC, nome)) == digest(
            os.path.join(V9, nome))
        check("identico: %s" % nome, igual,
              "" if igual else "corrija as duas copias na mesma mudanca")

    for nome in DIVERGIDOS:
        diferente = digest(os.path.join(SRC, nome)) != digest(
            os.path.join(V9, nome))
        check("divergido (declarado): %s" % nome, diferente,
              "" if diferente else
              "ficou identico: mova para IDENTICOS neste teste")

    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())

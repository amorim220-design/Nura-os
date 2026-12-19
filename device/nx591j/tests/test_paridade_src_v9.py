#!/usr/bin/env python3
"""Arquivamento da arvore legada src/ (M24, decisao do Johnny).

Em 17/12/2026 a arvore legada `device/nx591j/src/` foi arquivada em
`archive/src-legado/` (ver archive/README.md). A fonte viva e unica
e `v9/src/`: roda no NX591J, o instalador a copia para
`/usr/share/nura/src` e os testes a exercitam. Este teste trava:

- `src/` legado nao volta a existir como arvore viva;
- o arquivo historico existe e esta marcado (archive/README.md);
- `v9/src/` so tem arquivos classificados abaixo -- modulo novo
  entra na lista na mesma mudanca;
- instalador/testes/ferramentas nao importam do legado.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NX = os.path.join(HERE, "..")
LEGADO = os.path.join(NX, "src")
ARQUIVO = os.path.join(NX, "archive", "src-legado")
V9 = os.path.join(NX, "v9", "src")

MODULOS_V9 = [
    "nura_apps.py", "nura_assistant.py", "nura_boot_media.py", "nura_boot_native.py",
    "nura_charge.py", "nura_controlcenter.py", "nura_explorer.py",
    "nura_fb.py", "nura_filemgr.py",
    "nura_game_mode_client.py", "nura_gamehub.py", "nura_gpu.py",
    "nura_input.py", "nura_keyboard.py", "nura_log.py", "nura_performance.py",
    "nura_recovery.py", "nura_shell.py", "nura_splash.py",
    "nura_start.py", "nura_sysinfo.py", "nura_terminal.py",
    "nura_theme.py", "nura_ui.py", "nura_window.py",
]

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


def ler(*partes):
    with open(os.path.join(*partes), encoding="utf-8") as f:
        return f.read()


def main():
    print("NURA OS — legado src/ arquivado, fonte unica v9/src (M24)")
    check("arvore legada src/ nao existe mais", not os.path.isdir(LEGADO))
    check("arquivo historico presente",
          os.path.isfile(os.path.join(ARQUIVO, "nura_shell.py")))
    readme = ler(NX, "archive", "README.md")
    check("archive/README.md marca o arquivo e a recuperacao",
          "src-legado" in readme and "git log" in readme)
    em_v9 = sorted(f for f in os.listdir(V9) if f.endswith(".py"))
    check("v9/src/ so tem modulos classificados",
          em_v9 == sorted(MODULOS_V9),
          "sem classificar: %s" % sorted(set(em_v9) ^ set(MODULOS_V9)))
    instalador = ler(NX, "packaging", "install-nura.sh")
    check("instalador copia v9/src para o destino src do aparelho",
          'cp -r "$SRC/v9/src" "$DEST/"' in instalador
          and '"$SRC/src"' not in instalador)
    for pasta in ("tests", "tools", "vm", "packaging"):
        base = os.path.join(NX, pasta)
        for nome in sorted(os.listdir(base)):
            if not nome.endswith((".py", ".sh")):
                continue
            if nome == os.path.basename(__file__):
                continue
            txt = ler(base, nome)
            check("%s/%s nao depende do legado" % (pasta, nome),
                  "archive/src-legado" not in txt
                  and '"..", "src"' not in txt)
    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Baixos B10-B14 da auditoria estatica de 16/12/2026 (repo/VM/tools).

B10 supply chain (curl --proto, SHA256SUMS cobre packaging/vm;
    pinagem de actions/imagem e lockfile sao residuo documentado em
    docs/SUPPLY-CHAIN.md -- workflows nao sao alterados aqui).
B11 /dev/kvm sem chmod a+rw (grupo kvm / setfacl revertido no trap).
B12 mock/previews: primario em mkdtemp 0700 / mkstemp 0600; copia
    legada /tmp/nura-shell.png p/ o CI so via O_EXCL|O_NOFOLLOW,
    nascendo 0600 e abrindo p/ 0644 no fim (previa sintetica; o job
    Alpine copia como root e o upload-artifact le como outro
    usuario). Existente/symlink nao e seguido nem sobrescrito.
B13 .gitignore completo, tools sem caminho pessoal, Vite em loopback.
B14 robustez: with, mortos removidos, ttl/on_focus, clamp de janela,
    wait() apos kill no terminal, splash por deadline, nura-test -I.
"""

import os
import re
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
NX = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(NX, "..", ".."))
sys.path.insert(0, os.path.join(NX, "src"))

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


def ler(*partes):
    with open(os.path.join(*partes), encoding="utf-8",
              errors="replace") as f:
        return f.read()


def main():
    print("NurArm OS — baixos B10-B14 (repo)")

    # ---- B10/B11: build-qemu.sh ----
    vm = ler(NX, "vm", "build-qemu.sh")
    check("B10 curl --proto https", vm.count("--proto '=https'") >= 2)
    check("B11 sem sudo chmod a+rw", "sudo chmod a+rw" not in vm)
    check("B11 setfacl so p/ usuario", 'setfacl -m "u:$(id -un):rw"' in vm)
    check("B11 ACL revertida no trap", "setfacl -x" in vm
          and "kvm_acl_user" in vm.split("trap", 1)[1].split("\n", 1)[0])

    sums = ler(REPO, "docs", "SHA256SUMS")
    for pasta in ("packaging", "vm"):
        for nome in sorted(os.listdir(os.path.join(NX, pasta))):
            rel = "device/nx591j/%s/%s" % (pasta, nome)
            check("B10 SHA256SUMS cobre %s" % rel, rel in sums)
    check("B10 residuo documentado",
          os.path.exists(os.path.join(REPO, "docs", "SUPPLY-CHAIN.md")))

    # ---- B13 ----
    gi = ler(REPO, ".gitignore")
    for padrao in ("id_ed25519", "id_rsa", "*.ovpn",
                   "wpa_supplicant.conf", ".bash_history"):
        check("B13 gitignore %s" % padrao, padrao in gi)
    check("B13 dev em loopback",
          "--host=127.0.0.1" in ler(REPO, "package.json")
          and "0.0.0.0" not in ler(REPO, "package.json"))
    check("B13 vite host loopback",
          "host: '127.0.0.1'" in ler(REPO, "vite.config.ts"))

    # ---- B12/B13 tools + shell ----
    for rel in ("tools/gen_previews.py", "tools/gen_previews.sh",
                "tools/preview.py", "tools/preview_apps.py"):
        txt = ler(NX, *rel.split("/"))
        codigo = "\n".join(l for l in txt.splitlines()
                           if not l.strip().startswith("#"))
        check("B12/B13 sem caminho previsivel/pessoal: %s" % rel,
              '"/tmp/nura' not in codigo and "/mnt/c/" not in codigo
              and 'OUT = "/tmp"' not in codigo)
    # shell: unica ocorrencia de /tmp/nura em codigo e o destino da
    # copia legada de compatibilidade com o CI, criada so via
    # O_CREAT|O_EXCL|O_NOFOLLOW 0600 (nunca segue/sobrescreve).
    helpers = []
    for rel in ("src/nura_shell.py", "v9/src/nura_shell.py"):
        txt = ler(NX, *rel.split("/"))
        codigo = "\n".join(l for l in txt.splitlines()
                           if not l.strip().startswith("#"))
        check("B12 %s so copia legada em /tmp" % rel,
              codigo.count('"/tmp/nura') == 1
              and 'destino="/tmp/nura-shell.png"' in codigo
              and "/mnt/c/" not in codigo)
        check("B12 %s copia legada O_EXCL|O_NOFOLLOW 0600" % rel,
              "os.O_WRONLY | os.O_CREAT | os.O_EXCL" in codigo
              and "os.O_NOFOLLOW" in codigo
              and "os.open(destino, flags, 0o600)" in codigo
              and "os.fchmod(saida.fileno(), 0o644)" in codigo)
        m = re.search(r"\ndef _copiar_mock_legado.*?\n\n\ndef main",
                      txt, re.S)
        helpers.append(m.group(0) if m else None)
    check("B12 helper espelhado src/v9", helpers[0] is not None
          and helpers[0] == helpers[1])
    check("B12 shell usa mkdtemp",
          "mkdtemp" in ler(NX, "src", "nura_shell.py")
          and "mkdtemp" in ler(NX, "v9", "src", "nura_shell.py"))
    check("B12 tools usam mkstemp/mkdtemp",
          "mkstemp" in ler(NX, "tools", "preview.py")
          and "mkdtemp" in ler(NX, "tools", "preview_apps.py"))

    # ---- B14 estatico ----
    for tree in ("src", "v9/src"):
        shell = ler(NX, tree, "nura_shell.py")
        window = ler(NX, tree, "nura_window.py")
        fb = ler(NX, tree, "nura_fb.py")
        term = ler(NX, tree, "nura_terminal.py")
        splash = ler(NX, tree, "nura_splash.py")
        check("B14 %s sem open().read()" % tree,
              not re.search(r"open\([^)]*\)\.read\(\)", shell))
        check("B14 %s modal morto removido" % tree,
              "modal = False" not in window)
        check("B14 %s blit morto removido" % tree,
              "def blit(self" not in fb)
        check("B14 %s terminal wait apos kill" % tree,
              term.count("kill()") >= 2
              and "proc.wait(timeout=0.5)" in term)
        check("B14 %s splash deadline" % tree,
              "time.sleep(dt)" not in splash
              and "monotonic" in splash)
    nt = ler(NX, "packaging", "nura-test")
    check("B14 nura-test python -I + env limpo",
          "python3 -IB" in nt and "env -i" in nt)

    # ---- B14 funcional: janela (clamp + se sem dupla contagem) ----
    from nura_window import App, Window
    app = App()
    win = Window(app, x=100, y=100, w=900, h=620)
    win.resizing = "se"
    ev = types.SimpleNamespace(type="drag", x=0, y=0, dx=50, dy=40)
    win.on_touch(ev)
    check("B14 resize se soma uma vez", (win.w, win.h) == (950, 660),
          "%sx%s" % (win.w, win.h))
    ev = types.SimpleNamespace(type="drag", x=0, y=0,
                               dx=99999, dy=99999)
    win.on_touch(ev)
    check("B14 resize com teto do desktop",
          win.w <= 1920 - win.x and win.h <= 1080 - win.y,
          "%sx%s" % (win.w, win.h))
    win2 = Window(App(), x=0, y=0, w=99999, h=99999)
    check("B14 tamanho inicial com teto",
          (win2.w, win2.h) == (1920, 1080))

    # ---- B14 funcional: notify ttl + teto; on_focus chamado ----
    from nura_shell import NuraShell
    sh = NuraShell.__new__(NuraShell)
    sh.notices, sh.dirty = [], False
    sh.notify("oi", ttl=9999)
    check("B14 ttl com teto", sh.notices[-1]["ttl"] == 60.0)
    sh.notify("oi2", ttl="lixo")
    check("B14 ttl invalido vira padrao", sh.notices[-1]["ttl"] == 4.0)
    for i in range(20):
        sh.notify("n%d" % i)
    check("B14 avisos com teto", len(sh.notices) <= 8)

    eventos = []

    class FakeApp(App):
        def on_focus(self, focused):
            eventos.append((self.title, focused))

    a1, a2 = FakeApp(), FakeApp()
    a1.title, a2.title = "um", "dois"
    w1, w2 = Window(a1), Window(a2)
    sh.windows, sh.focus, sh.key_focus = [w1, w2], w1, None
    sh.focus_window(w2)
    check("B14 on_focus notificado na troca",
          eventos == [("um", False), ("dois", True)], str(eventos))
    sh.close_window(w2)
    check("B14 on_focus notificado no fechar",
          eventos[-2:] == [("dois", False), ("um", True)], str(eventos))

    # ---- B14 funcional: splash fps com clamp ----
    from nura_splash import Splash
    check("B14 splash fps=0 nao divide por zero",
          Splash(dirs=["/nao-existe"], fps=0).fps == 1)
    check("B14 splash fps com teto",
          Splash(dirs=["/nao-existe"], fps=9999).fps == 120)

    # ---- B14 funcional: terminal kill+wait ----
    import nura_terminal as NT

    class FakeProc:
        def __init__(self):
            self.stdin = types.SimpleNamespace(close=lambda: None)
            self.killed = 0
            self.waits = 0

        def terminate(self):
            pass

        def kill(self):
            self.killed += 1

        def wait(self, timeout=None):
            self.waits += 1
            if self.waits == 1:
                raise NT.subprocess.TimeoutExpired("x", timeout)
            return 0

    sessao = NT.ShellSession.__new__(NT.ShellSession)
    sessao._closed, sessao.mode = False, "pipe"
    sessao._proc = FakeProc()
    sessao._pid, sessao._fd, sessao._in_fd = None, None, None
    sessao._reaped = True
    sessao.close()
    check("B14 close: kill seguido de wait",
          sessao._proc.killed == 1 and sessao._proc.waits == 2)

    # ---- B12 funcional: copia legada segura ----
    import stat
    import tempfile
    from nura_shell import _copiar_mock_legado
    with tempfile.TemporaryDirectory() as td:
        origem = os.path.join(td, "nura-shell.png")
        with open(origem, "wb") as f:
            f.write(b"PNG-primario")
        destino = os.path.join(td, "legado.png")
        check("B12 copia legada cria arquivo novo",
              _copiar_mock_legado(origem, destino) is True
              and open(destino, "rb").read() == b"PNG-primario")
        check("B12 copia legada final 0644 (artefato do CI legivel)",
              stat.S_IMODE(os.stat(destino).st_mode) == 0o644)
        with open(origem, "wb") as f:
            f.write(b"PNG-novo")
        check("B12 copia legada nao sobrescreve existente",
              _copiar_mock_legado(origem, destino) is False
              and open(destino, "rb").read() == b"PNG-primario")
        alvo = os.path.join(td, "alvo.txt")
        with open(alvo, "wb") as f:
            f.write(b"intocado")
        link = os.path.join(td, "link.png")
        os.symlink(alvo, link)
        check("B12 copia legada nao segue symlink pre-plantado",
              _copiar_mock_legado(origem, link) is False
              and open(alvo, "rb").read() == b"intocado"
              and os.path.islink(link))

    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())

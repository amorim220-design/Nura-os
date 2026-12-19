#!/usr/bin/env python3
"""Regressao A1/M1/M2 (Chromium) e A3/M9 (filemgr) da auditoria estatica.

Filemgr: toda escrita (copy/move/mkdir/touch/rename) confina a root e
respeita PROTECTED em origem e destino; copy nao segue symlink de
destino nem preserva bits especiais/link absoluto.
Chromium: ambiente allowlist, perfil privado 0700 descartavel e
decisao de sandbox explicita/testavel (sem remover --no-sandbox as
cegas: so liga com helper setuid ou user namespaces comprovados).
"""
import ast
import importlib.util
import os
import stat
import sys
import tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
DEVICE = os.path.dirname(BASE)
falhas = []


def check(nome, cond):
    print("  [%s] %s" % ("OK" if cond else "FALHA", nome))
    if not cond:
        falhas.append(nome)


def load_filemgr(tree):
    path = os.path.join(DEVICE, tree, "nura_filemgr.py")
    spec = importlib.util.spec_from_file_location("fm_" + tree.replace("/", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def recusa(fn):
    try:
        fn()
    except Exception:
        return True
    return False


def test_filemgr(tree):
    print("\n=== filemgr %s: guardas de escrita (A3/M9) ===" % tree)
    fm_mod = load_filemgr(tree)
    with tempfile.TemporaryDirectory() as tmp:
        raiz = os.path.join(tmp, "raiz")
        fora = os.path.join(tmp, "fora")
        os.makedirs(os.path.join(raiz, "docs"))
        os.makedirs(fora)
        origem = os.path.join(raiz, "docs", "a.txt")
        with open(origem, "w") as fh:
            fh.write("ola\n")
        secreto = os.path.join(fora, "secreto.txt")
        with open(secreto, "w") as fh:
            fh.write("segredo\n")
        fm = fm_mod.FileManager(root=raiz, log_to_file=False)

        check("copy legitimo dentro da root",
              fm.copy(origem, os.path.join(raiz, "copia.txt"))["ok"])
        check("copy p/ fora da root (absoluto) recusado",
              recusa(lambda: fm.copy(origem, os.path.join(fora, "x.txt"))))
        check("copy p/ fora da root (..) recusado",
              recusa(lambda: fm.copy(origem, "../fora/x.txt")))
        check("copy de origem fora da root recusado",
              recusa(lambda: fm.copy(secreto, os.path.join(raiz, "s.txt"))))
        check("copy overwrite fora da root recusado e alvo intacto",
              recusa(lambda: fm.copy(origem, secreto, overwrite=True))
              and open(secreto).read() == "segredo\n")
        check("move p/ fora da root recusado, origem intacta",
              recusa(lambda: fm.move(origem, os.path.join(fora, "a.txt")))
              and os.path.exists(origem))
        check("move de origem fora da root recusado",
              recusa(lambda: fm.move(secreto, os.path.join(raiz, "s.txt")))
              and os.path.exists(secreto))
        check("mkdir fora da root recusado",
              recusa(lambda: fm.mkdir(os.path.join(fora, "nova"))))
        check("mkdir parents escapando recusado",
              recusa(lambda: fm.mkdir("../fora/a/b", parents=True)))
        check("touch fora da root recusado",
              recusa(lambda: fm.touch(os.path.join(fora, "novo.txt"))))
        check("rename p/ fora via symlink de diretorio recusado",
              _rename_symlink(fm, raiz, fora))
        # PROTECTED sem root: escrever em /etc tem de ser recusado
        fm2 = fm_mod.FileManager(log_to_file=False)
        check("copy p/ /etc recusado (PROTECTED)",
              recusa(lambda: fm2.copy(origem, "/etc/nura-teste-altos")))
        check("touch em /etc recusado (PROTECTED)",
              recusa(lambda: fm2.touch("/etc/nura-teste-altos")))
        check("mkdir em /etc recusado (PROTECTED)",
              recusa(lambda: fm2.mkdir("/etc/nura-teste-altos")))
        check("move de origem protegida recusado",
              recusa(lambda: fm2.move("/etc/hostname",
                                      os.path.join(raiz, "h.txt"))))
        # M9: destino symlink nao e seguido
        alvo = os.path.join(raiz, "alvo.txt")
        with open(alvo, "w") as fh:
            fh.write("intacto\n")
        link = os.path.join(raiz, "link.txt")
        os.symlink(alvo, link)
        check("copy sobre destino symlink recusado, alvo intacto",
              recusa(lambda: fm.copy(origem, link, overwrite=True))
              and open(alvo).read() == "intacto\n")
        # M9: bits especiais mascarados
        suid = os.path.join(raiz, "suid.bin")
        with open(suid, "w") as fh:
            fh.write("x")
        os.chmod(suid, 0o4755)
        destino = os.path.join(raiz, "suid-copia.bin")
        fm.copy(suid, destino)
        check("copy mascara setuid (modo <= 0o777)",
              stat.S_IMODE(os.stat(destino).st_mode) & 0o7000 == 0)
        # M9: arvore nao preserva link absoluto/externo
        arvore = os.path.join(raiz, "arvore")
        os.makedirs(arvore)
        with open(os.path.join(arvore, "f.txt"), "w") as fh:
            fh.write("f\n")
        os.symlink(secreto, os.path.join(arvore, "externo"))
        os.symlink("f.txt", os.path.join(arvore, "interno"))
        fm.copy(arvore, os.path.join(raiz, "arvore-copia"))
        copia_ext = os.path.join(raiz, "arvore-copia", "externo")
        check("copytree nao preserva link p/ fora",
              not os.path.islink(copia_ext))
        check("copytree preserva arquivo comum",
              open(os.path.join(raiz, "arvore-copia", "f.txt")).read() == "f\n")


def _rename_symlink(fm, raiz, fora):
    linkdir = os.path.join(raiz, "atalho")
    try:
        os.symlink(fora, linkdir)
    except OSError:
        return False
    alvo = os.path.join(raiz, "docs", "a.txt")
    return recusa(lambda: fm.rename(os.path.join(linkdir, "secreto.txt"),
                                    "roubado.txt"))


def load_desktop_helpers():
    path = os.path.join(DEVICE, "v9", "desktop", "desktop.py")
    tree = ast.parse(open(path, "rb").read())
    nomes = {"_chromium_env", "_chromium_profile", "_chromium_sandbox",
             "_chromium_args", "_chromium_sandbox_helper",
             "_userns_disponivel", "_chromium_gpu", "_chromium_url"}
    nodes = [n for n in tree.body
             if (isinstance(n, ast.FunctionDef) and n.name in nomes)
             or (isinstance(n, ast.Assign) and any(
                 isinstance(t, ast.Name)
                 and t.id in ("_CHROMIUM_ENV_ALLOW",
                              "_CHROMIUM_GPU_FLAGS")
                 for t in n.targets))]
    ns = {"os": os, "stat": stat, "tempfile": tempfile,
          "shutil": __import__("shutil")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, "exec"), ns)
    return ns


def test_chromium():
    print("\n=== Chromium: ambiente/perfil/sandbox (A1/M1/M2) ===")
    ns = load_desktop_helpers()
    check("helpers de lancamento existem",
          all(k in ns for k in ("_chromium_env", "_chromium_profile",
                                "_chromium_sandbox", "_chromium_args")))
    if "_chromium_env" not in ns:
        return
    with tempfile.TemporaryDirectory() as tmp:
        runtime = os.path.join(tmp, "run")
        os.makedirs(runtime)
        os.chmod(runtime, 0o700)
        perfil = ns["_chromium_profile"]({"XDG_RUNTIME_DIR": runtime})
        check("perfil privado 0700 sob XDG_RUNTIME_DIR",
              os.path.isdir(perfil)
              and stat.S_IMODE(os.stat(perfil).st_mode) == 0o700
              and os.path.dirname(perfil) == runtime)
        perfil2 = ns["_chromium_profile"]({"XDG_RUNTIME_DIR": runtime})
        check("perfil imprevisivel (mkdtemp, nao fixo)", perfil != perfil2)
        sujo = {
            "PATH": "/usr/bin", "LANG": "pt_BR.UTF-8", "DISPLAY": ":99",
            "LD_PRELOAD": "/tmp/evil.so", "LD_LIBRARY_PATH": "/tmp",
            "PYTHONPATH": "/tmp", "SSH_AUTH_SOCK": "/tmp/agent",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/bus",
            "WAYLAND_DISPLAY": "wayland-1", "XDG_CONFIG_HOME": "/tmp/x",
            "HOME": "/home/dev", "NURA_CHROMIUM_SANDBOX": "off",
        }
        env = ns["_chromium_env"](sujo, perfil)
        check("ambiente sem LD_*/PYTHON*/SSH/DBUS/WAYLAND",
              not any(k.startswith(("LD_", "PYTHON")) or k in
                      ("SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS",
                       "WAYLAND_DISPLAY", "XDG_CONFIG_HOME",
                       "NURA_CHROMIUM_SANDBOX") for k in env))
        check("ambiente mantem DISPLAY=:0, HOME=perfil, PATH, LANG",
              env.get("DISPLAY") == ":0" and env.get("HOME") == perfil
              and env.get("PATH") == "/usr/bin"
              and env.get("LANG") == "pt_BR.UTF-8")
        # sandbox: decisao explicita, sem remover a flag as cegas
        check("sandbox=off mantem --no-sandbox",
              ns["_chromium_sandbox"]({"NURA_CHROMIUM_SANDBOX": "off"},
                                      euid=1000, helper=None,
                                      userns=False) is False)
        check("sandbox=on liga (sem a flag)",
              ns["_chromium_sandbox"]({"NURA_CHROMIUM_SANDBOX": "on"},
                                      euid=1000, helper=None,
                                      userns=False) is True)
        check("auto sem helper/userns mantem --no-sandbox (fallback)",
              ns["_chromium_sandbox"]({}, euid=1000, helper=None,
                                      userns=False) is False)
        check("auto com userns comprovado liga o sandbox",
              ns["_chromium_sandbox"]({}, euid=1000, helper=None,
                                      userns=True) is True)
        check("auto como root nunca liga (sandbox nao sobe)",
              ns["_chromium_sandbox"]({}, euid=0, helper="/x",
                                      userns=True) is False)
        args = ns["_chromium_args"](perfil, (160, 110, 1600, 830),
                                    sandbox=False)
        check("args com --user-data-dir do perfil",
              ("--user-data-dir=" + perfil) in args)
        check("args sem sandbox incluem --no-sandbox",
              "--no-sandbox" in args)
        args_on = ns["_chromium_args"](perfil, (160, 110, 1600, 830),
                                       sandbox=True)
        check("args com sandbox nao incluem --no-sandbox",
              "--no-sandbox" not in args_on)


if __name__ == "__main__":
    print("NurArm OS — regressao A1/M1/M2/A3/M9 (seguranca)")
    test_filemgr("v9/src")
    test_chromium()
    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    sys.exit(1 if falhas else 0)

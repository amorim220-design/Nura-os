#!/usr/bin/env python3
"""Etapa A GPU (19/12/2026): xinput/scrot no instalador + teto do
cache do Chromium no overlay.

- Instalador garante xinput (reataque do toque pos-wake, PR #49) e
  scrot (screenshot de diagnostico; pacote Alpine community
  ~20 KiB, ffmpeg nao cabe no overlay de 256 MB), com conferencia
  final que falha alto nomeando o pacote.
- nura-cache-limpeza.py poda o cache do perfil padrao do Chromium
  (legado/sessoes manuais; port web agora usa perfil descartavel
  na janela de jogo) e o cache de shaders da Mesa do HOME dev ate
  o teto, so dentro de diretorios de cache conhecidos:
  saves/dados do dono (Bookmarks, History, Local Storage,
  IndexedDB) nunca sao tocados, Chromium rodando pula tudo,
  symlink nao e seguido.
- Instalador garante chromium-angle (libs ANGLE) e o cache Mesa
  dev:dev 0700, com verificacao final que falha alto.

Sem aparelho e sem pytest:  python3 test_cache_limpeza.py
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(HERE, "..")
PKG = os.path.join(BASE, "packaging")

falhas = []


def check(nome, cond, detalhe=""):
    if cond:
        print("  [ OK ] %s" % nome)
    else:
        print("  [FALHA] %s %s" % (nome, detalhe))
        falhas.append(nome)
    return bool(cond)


def ler(*partes):
    with open(os.path.join(*partes), encoding="utf-8") as f:
        return f.read()


spec = importlib.util.spec_from_file_location(
    "nura_cache_limpeza", os.path.join(PKG, "nura-cache-limpeza.py"))
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


def escrever(caminho, tamanho, idade_s=0):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "wb") as f:
        f.write(b"x" * tamanho)
    quando = time.time() - idade_s
    os.utime(caminho, (quando, quando))


def montar_home(tmp):
    """HOME falso: cache velho/novo + dados do dono intocaveis."""
    home = os.path.join(tmp, "home")
    perfil = os.path.join(home, ".config", "chromium", "Default")
    # Cache: 3 arquivos de 400 KiB (velho, medio, novo) em lugares
    # diferentes da allowlist + XDG cache.
    escrever(os.path.join(perfil, "Cache", "velho"), 400 * 1024,
             idade_s=3000)
    escrever(os.path.join(perfil, "Code Cache", "medio"), 400 * 1024,
             idade_s=2000)
    escrever(os.path.join(home, ".cache", "chromium", "Default",
                          "Cache", "novo"), 400 * 1024, idade_s=1000)
    escrever(os.path.join(perfil, "Service Worker", "CacheStorage",
                          "sw"), 100 * 1024, idade_s=4000)
    # Dados do dono: nunca podem sumir, nem acima do teto.
    for nome in ("Bookmarks", "History", "Cookies", "Login Data"):
        escrever(os.path.join(perfil, nome), 500 * 1024, idade_s=9000)
    escrever(os.path.join(perfil, "Local Storage", "leveldb", "save"),
             500 * 1024, idade_s=9000)
    escrever(os.path.join(perfil, "IndexedDB", "jogo.leveldb", "save"),
             500 * 1024, idade_s=9000)
    escrever(os.path.join(perfil, "Service Worker", "Database", "db"),
             500 * 1024, idade_s=9000)
    return home


def dados_intactos(home):
    perfil = os.path.join(home, ".config", "chromium", "Default")
    for rel in ("Bookmarks", "History", "Cookies", "Login Data",
                os.path.join("Local Storage", "leveldb", "save"),
                os.path.join("IndexedDB", "jogo.leveldb", "save"),
                os.path.join("Service Worker", "Database", "db")):
        if not os.path.isfile(os.path.join(perfil, rel)):
            return False
    return True


def test_poda():
    print("\n=== poda do cache ate o teto ===")
    with tempfile.TemporaryDirectory() as tmp:
        home = montar_home(tmp)
        # Total cache = 1300 KiB; teto 800 KiB: sai o mais velho
        # (sw 100 + velho 400 = 500) e para (800 restantes).
        antes, removidos, n = cache.podar_cache(home, 800 * 1024)
        perfil = os.path.join(home, ".config", "chromium", "Default")
        check("mede so o cache (dados fora da conta)",
              antes == 1300 * 1024, str(antes))
        check("remove os mais antigos primeiro",
              n == 2 and removidos == 500 * 1024
              and not os.path.exists(os.path.join(perfil, "Cache",
                                                  "velho"))
              and not os.path.exists(os.path.join(
                  perfil, "Service Worker", "CacheStorage", "sw")))
        check("cache recente fica",
              os.path.isfile(os.path.join(perfil, "Code Cache", "medio"))
              and os.path.isfile(os.path.join(
                  home, ".cache", "chromium", "Default", "Cache",
                  "novo")))
        check("dados do dono intactos acima do teto",
              dados_intactos(home))
        # Segunda passada ja esta no teto: nao apaga mais nada.
        antes2, removidos2, n2 = cache.podar_cache(home, 800 * 1024)
        check("no teto nao apaga nada",
              antes2 == 800 * 1024 and removidos2 == 0 and n2 == 0)
        # Teto 0 = poda desligada.
        _a, removidos3, n3 = cache.podar_cache(home, 0)
        check("teto 0 desliga a poda", removidos3 == 0 and n3 == 0)


def test_dry_run_e_symlink():
    print("\n=== dry-run e symlink ===")
    with tempfile.TemporaryDirectory() as tmp:
        home = montar_home(tmp)
        fora = os.path.join(tmp, "fora")
        escrever(os.path.join(fora, "alvo"), 900 * 1024, idade_s=9000)
        perfil = os.path.join(home, ".config", "chromium", "Default")
        os.symlink(os.path.join(fora, "alvo"),
                   os.path.join(perfil, "Cache", "link"))
        antes, removidos, n = cache.podar_cache(home, 10 * 1024,
                                                dry=True)
        check("dry-run nao apaga nem segue symlink",
              os.path.isfile(os.path.join(perfil, "Cache", "velho"))
              and antes == 1300 * 1024 and n >= 1)
        cache.podar_cache(home, 10 * 1024)
        check("alvo do symlink fora do HOME intacto",
              os.path.isfile(os.path.join(fora, "alvo"))
              and os.path.islink(os.path.join(perfil, "Cache", "link")))
        check("dados do dono intactos apos poda total do cache",
              dados_intactos(home))


def test_chromium_rodando_e_orfaos():
    print("\n=== Chromium rodando pula; orfaos descartaveis ===")
    with tempfile.TemporaryDirectory() as tmp:
        proc = os.path.join(tmp, "proc")
        os.makedirs(os.path.join(proc, "123"))
        with open(os.path.join(proc, "123", "cmdline"), "wb") as f:
            f.write(b"/usr/bin/chromium\0--no-first-run\0")
        os.makedirs(os.path.join(proc, "124"))
        with open(os.path.join(proc, "124", "cmdline"), "wb") as f:
            f.write(b"/usr/bin/python3\0nura_shell.py\0")
        check("detecta Chromium no /proc",
              cache.chromium_rodando(proc))
        os.remove(os.path.join(proc, "123", "cmdline"))
        check("sem Chromium nao bloqueia",
              not cache.chromium_rodando(proc))

        base = os.path.join(tmp, "tmp")
        velho = os.path.join(base, "nura-chromium-velho")
        escrever(os.path.join(velho, "Cache", "x"), 1024)
        quando = time.time() - 3600
        os.utime(velho, (quando, quando))
        novo = os.path.join(base, "nura-chromium-novo")
        escrever(os.path.join(novo, "Cache", "x"), 1024)
        outro = os.path.join(base, "outra-coisa")
        escrever(os.path.join(outro, "x"), 1024)
        quando = time.time() - 3600
        os.utime(outro, (quando, quando))
        n, _bytes = cache.remover_orfaos(base)
        check("orfaos velhos saem, novos e alheios ficam",
              n == 1 and not os.path.exists(velho)
              and os.path.isdir(novo) and os.path.isdir(outro))


def test_main():
    print("\n=== main: HOME invalido e teto por ambiente ===")
    with tempfile.TemporaryDirectory() as tmp:
        home = montar_home(tmp)
        env = dict(os.environ, NURA_CACHE_HOME=home,
                   NURA_CACHE_TETO_MB="1",
                   NURA_CACHE_TMP=os.path.join(tmp, "tmp"),
                   NURA_CACHE_PROC=os.path.join(tmp, "proc-vazio"),
                   NURA_CACHE_LOG=os.path.join(tmp, "cache.log"))
        os.makedirs(env["NURA_CACHE_PROC"])
        rc = cache.main([], env)
        perfil = os.path.join(home, ".config", "chromium", "Default")
        check("main poda ate 1 MiB e loga",
              rc == 0
              and not os.path.exists(os.path.join(perfil, "Cache",
                                                  "velho"))
              and dados_intactos(home)
              and "cache:" in ler(tmp, "cache.log"))
        rc = cache.main([], dict(env, NURA_CACHE_HOME="/"))
        check("HOME=/ recusado sem apagar", rc == 1)
        rc = cache.main(["--nada"], env)
        check("argumento desconhecido sai 2", rc == 2)


def test_cache_mesa():
    print("\n=== cache Mesa no mesmo teto ===")
    with tempfile.TemporaryDirectory() as tmp:
        home = montar_home(tmp)
        # Shader cache da Mesa velho e grande: entra na conta e e
        # podado antes do cache recente do Chromium.
        escrever(os.path.join(home, ".cache", "mesa_shader_cache",
                              "velho"), 600 * 1024, idade_s=5000)
        escrever(os.path.join(home, ".cache", "mesa_shader_cache_db",
                              "velho"), 100 * 1024, idade_s=4500)
        raizes = cache.raizes_cache(home)
        check("raizes incluem mesa_shader_cache[_db]",
              any(r.endswith("mesa_shader_cache") for r in raizes)
              and any(r.endswith("mesa_shader_cache_db")
                      for r in raizes), raizes)
        antes, removidos, n = cache.podar_cache(home, 800 * 1024)
        check("cache Mesa conta no teto (1300+700 KiB)",
              antes == 2000 * 1024, str(antes))
        check("Mesa velho podado, dados do dono intactos",
              removidos >= 700 * 1024 and n >= 2
              and not os.path.exists(os.path.join(
                  home, ".cache", "mesa_shader_cache", "velho"))
              and dados_intactos(home))
        # Symlink de cache Mesa nao e seguido nem contado.
        fora = os.path.join(tmp, "fora-mesa")
        escrever(os.path.join(fora, "alvo"), 900 * 1024, idade_s=9000)
        link_home = os.path.join(tmp, "home-link")
        os.makedirs(os.path.join(link_home, ".cache"))
        os.symlink(fora, os.path.join(link_home, ".cache",
                                      "mesa_shader_cache"))
        check("mesa_shader_cache symlink fora das raizes",
              cache.raizes_cache(link_home) == [])
        cache.podar_cache(link_home, 10 * 1024)
        check("alvo do symlink Mesa intacto",
              os.path.isfile(os.path.join(fora, "alvo")))


def test_instalador():
    print("\n=== instalador: xinput/scrot + cache ===")
    s = ler(PKG, "install-nura.sh")
    check("apk das ferramentas inclui xinput e scrot",
          "apk_instala_lista xset util-linux iw xinput scrot" in s)
    check("conferencia final falha alto: xinput",
          "conferir_binario xinput xinput" in s)
    check("conferencia final falha alto: scrot",
          "conferir_binario scrot scrot" in s)
    check("origem conferida inclui nura-cache-limpeza.py",
          "packaging/nura-cache-limpeza.py" in s)
    check("cache-limpeza instalado em $DEST e conferido no fim",
          s.count('"$DEST/nura-cache-limpeza.py"') >= 3)
    # ANGLE: subpacote garantido pelas libs, nao so pelo binario.
    check("instalador garante chromium-angle pelas libs ANGLE",
          'CAPTURA_PKGS="$CAPTURA_PKGS chromium-angle"' in s
          and "/usr/lib/chromium/libEGL.so" in s
          and "/usr/lib/chromium/libGLESv2.so" in s)
    check("verificacao final falha alto sem ANGLE",
          "FALTA biblioteca ANGLE" in s
          and "pacote Alpine: chromium-angle" in s)
    # Cache Mesa: diretorio dev:dev 0700, symlink nao seguido e
    # escrita do dev conferida no fim.
    check("cache Mesa dev:dev 0700 sem seguir symlink",
          "MESA_CACHE=/home/dev/.cache/mesa_shader_cache" in s
          and 'chown -R dev:dev "$MESA_CACHE"' in s
          and 'chmod 0700 "$MESA_CACHE"' in s
          and '[ -L "$MESA_CACHE" ]' in s)
    check("verificacao final confere escrita do dev no cache Mesa",
          'runuser -u dev -- test -w "$MESA_CACHE"' in s
          and "FALTA: cache Mesa gravavel pelo dev" in s)
    # Dry-run mostra o plano novo e nao escreve nada.
    env = dict(os.environ, NURA_INSTALL_FREE_KB="999999999")
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("dry-run mostra xinput/scrot e teto de cache",
          r.returncode == 0 and "xinput scrot" in r.stdout
          and "teto de 64 MiB" in r.stdout
          and "chromium-angle" in r.stdout
          and "mesa_shader_cache" in r.stdout,
          "rc=%d saida=%r" % (r.returncode, r.stdout[:300]))
    # Unidades: limpeza antes do desktop, sem bloquear o boot.
    unit = ler(PKG, "nura-shell.service")
    check("systemd: ExecStartPre do cache com '-' (nao bloqueia)",
          "ExecStartPre=-/usr/bin/python3 -B "
          "/usr/share/nura/nura-cache-limpeza.py" in unit)
    check("systemd: cache roda depois de criar /run/nura/cache.log",
          unit.index("/run/nura/cache.log")
          < unit.index("nura-cache-limpeza.py"))
    initd = ler(PKG, "nura-shell.initd")
    check("OpenRC: cache como dev no start_pre, sem bloquear",
          "su dev" in initd and "nura-cache-limpeza.py" in initd
          and "|| true" in initd)


def main():
    test_poda()
    test_dry_run_e_symlink()
    test_chromium_rodando_e_orfaos()
    test_main()
    test_cache_mesa()
    test_instalador()
    print("\n%s" % ("TUDO OK" if not falhas
                    else "FALHAS: %s" % ", ".join(falhas)))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())

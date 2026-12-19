#!/usr/bin/env python3
"""NurArm OS -- teto do cache do Chromium no overlay (Etapa A GPU).

O perfil padrao do Chromium nao tem teto de cache: em
19/12/2026 o overlay de 256 MB estava 66% usado, quase tudo cache
do Chromium. Sessao de GPU morrendo por overlay cheio viraria falso
diagnostico, entao o cache ganha teto antes dela. Port web nao
alimenta mais esse perfil (janela de jogo do desktop, perfil
descartavel proprio fora do overlay, apagado ao fechar); a poda
segue valendo para o cache legado ja gravado e para sessoes
manuais no perfil padrao, sem tocar saves/dados do dono.

Roda no ExecStartPre do nura-shell (como dev, antes do desktop,
com '-' no systemd: falha aqui nunca bloqueia o boot) e pode ser
rodado a mao para diagnostico. Regras de seguranca:

- So apaga dentro de diretorios de CACHE conhecidos (allowlist de
  nomes) em ~/.cache/chromium, ~/.config/chromium e no cache de
  shaders da Mesa (~/.cache/mesa_shader_cache[_db], que sessoes
  ANGLE/GLES com HOME do dev alimentam e tambem cresce no
  overlay; na janela embutida HOME e o perfil descartavel, entao
  esse cache nasce/morre com o perfil, fora desta poda).
  Bookmarks,
  History, Cookies, Login Data, Local Storage, IndexedDB e
  Service Worker (fora CacheStorage/ScriptCache) NUNCA sao tocados:
  e onde moram saves e dados do dono.
- Se algum Chromium estiver rodando, nao apaga nada (cache em uso
  nao se poda por baixo do processo).
- Nao segue symlink: raiz de cache que resolve para fora do HOME e
  pulada, arquivo symlink nao e contado nem apagado, e so arquivo
  do proprio uid entra na poda.
- Abaixo do teto, nao apaga nada. Acima, apaga os arquivos de cache
  mais antigos primeiro ate voltar ao teto (o cache recente do
  perfil padrao fica).
- Perfis descartaveis orfaos (nura-chromium-* do desktop --
  navegador e janela de jogo --, que ja nascem com teto proprio
  de cache) sao removidos quando velhos e sem Chromium rodando:
  sao lixo por desenho, nao dado do dono.

Teto padrao: 64 MiB (NURA_CACHE_TETO_MB sobrescreve; 0 = nao poda
o perfil padrao, so remove orfaos). --dry-run mostra sem apagar.
Log: stdout e /run/nura/cache.log se existir o diretorio
(NURA_CACHE_LOG sobrescreve; log com teto proprio).
"""

import os
import shutil
import sys
import time

TETO_PADRAO_MB = 64
LOG_TETO_BYTES = 256 * 1024
ORFAO_IDADE_MIN_S = 120

# Nomes de diretorio que sao cache puro do Chromium, em qualquer
# profundidade dentro do perfil (Default/, Profile N/, raiz).
CACHE_NOMES = frozenset({
    "Cache",
    "Code Cache",
    "GPUCache",
    "Media Cache",
    "Application Cache",
    "CacheStorage",       # Service Worker/CacheStorage
    "ScriptCache",        # Service Worker/ScriptCache
    "ShaderCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    "DawnCache",
    "component_crx_cache",
    "extensions_crx_cache",
})

CHROMIUM_NOMES = frozenset({
    "chromium", "chromium-browser", "chrome", "google-chrome",
    "google-chrome-stable",
})


def _log(linhas, environ):
    texto = "\n".join(linhas)
    print(texto)
    caminho = environ.get("NURA_CACHE_LOG") or "/run/nura/cache.log"
    try:
        if os.path.isdir(os.path.dirname(caminho)):
            if os.path.isfile(caminho) \
                    and os.path.getsize(caminho) > LOG_TETO_BYTES:
                with open(caminho, "rb") as fh:
                    cauda = fh.read()[-LOG_TETO_BYTES // 4:]
                with open(caminho, "wb") as fh:
                    fh.write(cauda)
            with open(caminho, "a", encoding="utf-8") as fh:
                fh.write(texto + "\n")
    except OSError:
        pass                      # log nunca derruba a limpeza


def chromium_rodando(proc="/proc"):
    """True se algum processo Chromium vivo (cmdline do /proc)."""
    try:
        entradas = os.listdir(proc)
    except OSError:
        return False
    for entrada in entradas:
        if not entrada.isdigit():
            continue
        try:
            with open(os.path.join(proc, entrada, "cmdline"),
                      "rb") as fh:
                bruto = fh.read()
        except OSError:
            continue
        argv0 = bruto.split(b"\0", 1)[0].decode("utf-8", "replace")
        if os.path.basename(argv0) in CHROMIUM_NOMES:
            return True
    return False


def _dentro(caminho, raiz):
    caminho = os.path.realpath(caminho)
    raiz = os.path.realpath(raiz)
    return caminho == raiz or caminho.startswith(raiz + os.sep)


def raizes_cache(home):
    """Diretorios de cache podaveis dentro do HOME (allowlist)."""
    raizes = []
    # ~/.cache/chromium e o cache de shaders da Mesa sao cache por
    # definicao (XDG). O da Mesa entra no mesmo teto: em sessao
    # ANGLE/GLES com HOME do dev ele e escrito a cada shader novo
    # e, sem poda, come o overlay igual ao cache do Chromium (na
    # janela embutida HOME e descartavel, fora daqui). Symlink nao
    # e seguido (mesma regra das outras raizes) e arquivo de outro
    # uid nao e podado -- o instalador garante o diretorio dev.
    for nome in ("chromium", "mesa_shader_cache",
                 "mesa_shader_cache_db"):
        xdg = os.path.join(home, ".cache", nome)
        if os.path.isdir(xdg) and not os.path.islink(xdg) \
                and _dentro(xdg, home):
            raizes.append(xdg)
    perfil = os.path.join(home, ".config", "chromium")
    if os.path.isdir(perfil) and not os.path.islink(perfil) \
            and _dentro(perfil, home):
        for dirpath, dirnames, _arquivos in os.walk(perfil):
            # Nao descer em symlink nem dentro de cache ja achado.
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(os.path.join(dirpath, d))]
            achados = [d for d in dirnames if d in CACHE_NOMES]
            for nome in achados:
                caminho = os.path.join(dirpath, nome)
                if _dentro(caminho, home):
                    raizes.append(caminho)
            dirnames[:] = [d for d in dirnames if d not in CACHE_NOMES]
    return raizes


def _arquivos_cache(raizes, uid):
    """(mtime, tamanho, caminho) dos arquivos podaveis."""
    arquivos = []
    for raiz in raizes:
        for dirpath, dirnames, nomes in os.walk(raiz):
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(os.path.join(dirpath, d))]
            for nome in nomes:
                caminho = os.path.join(dirpath, nome)
                try:
                    st = os.lstat(caminho)
                except OSError:
                    continue
                if os.path.islink(caminho) or st.st_uid != uid:
                    continue
                arquivos.append((st.st_mtime, st.st_size, caminho))
    return arquivos


def _remove_vazios(raizes, dry):
    for raiz in raizes:
        for dirpath, _dirnames, _nomes in os.walk(raiz, topdown=False):
            if dirpath == raiz:
                continue
            try:
                if not os.listdir(dirpath) and not dry:
                    os.rmdir(dirpath)
            except OSError:
                pass


def podar_cache(home, teto_bytes, uid=None, dry=False):
    """Poda o cache ate o teto; devolve (antes, removidos_bytes, n)."""
    if uid is None:
        uid = os.getuid()
    raizes = raizes_cache(home)
    arquivos = _arquivos_cache(raizes, uid)
    antes = sum(tamanho for _mtime, tamanho, _c in arquivos)
    if teto_bytes <= 0 or antes <= teto_bytes:
        return antes, 0, 0
    removidos = 0
    n = 0
    for _mtime, tamanho, caminho in sorted(arquivos):
        if antes - removidos <= teto_bytes:
            break
        if dry:
            removidos += tamanho
            n += 1
            continue
        try:
            os.unlink(caminho)
        except OSError:
            continue
        removidos += tamanho
        n += 1
    _remove_vazios(raizes, dry)
    return antes, removidos, n


def remover_orfaos(base_tmp, uid=None, agora=None, dry=False):
    """Perfis descartaveis nura-chromium-* velhos; devolve (n, bytes)."""
    if uid is None:
        uid = os.getuid()
    if agora is None:
        agora = time.time()
    n = 0
    total = 0
    try:
        entradas = os.listdir(base_tmp)
    except OSError:
        return 0, 0
    for nome in entradas:
        if not nome.startswith("nura-chromium-"):
            continue
        caminho = os.path.join(base_tmp, nome)
        try:
            st = os.lstat(caminho)
        except OSError:
            continue
        if os.path.islink(caminho) or not os.path.isdir(caminho) \
                or st.st_uid != uid \
                or agora - st.st_mtime < ORFAO_IDADE_MIN_S:
            continue
        tamanho = 0
        for dirpath, _d, nomes in os.walk(caminho):
            for arq in nomes:
                try:
                    tamanho += os.lstat(
                        os.path.join(dirpath, arq)).st_size
                except OSError:
                    pass
        if not dry:
            shutil.rmtree(caminho, ignore_errors=True)
            if os.path.exists(caminho):
                continue
        n += 1
        total += tamanho
    return n, total


def main(argv=None, environ=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    dry = False
    for arg in argv:
        if arg == "--dry-run":
            dry = True
        elif arg in ("-h", "--help"):
            print("uso: nura-cache-limpeza.py [--dry-run]")
            return 0
        else:
            print("ERRO: argumento desconhecido: %s" % arg,
                  file=sys.stderr)
            print("uso: nura-cache-limpeza.py [--dry-run]",
                  file=sys.stderr)
            return 2
    home = environ.get("NURA_CACHE_HOME") or environ.get("HOME") or ""
    if not home or not os.path.isabs(home) or home == "/" \
            or not os.path.isdir(home):
        _log(["cache: HOME invalido (%r); nada apagado" % home], environ)
        return 1
    try:
        teto_mb = int(environ.get("NURA_CACHE_TETO_MB")
                      or TETO_PADRAO_MB)
    except ValueError:
        teto_mb = TETO_PADRAO_MB
    if chromium_rodando(environ.get("NURA_CACHE_PROC") or "/proc"):
        _log(["cache: Chromium rodando; limpeza pulada "
              "(nao podar cache em uso)"], environ)
        return 0
    antes, removidos, n = podar_cache(home, teto_mb * 1024 * 1024,
                                       dry=dry)
    base_tmp = environ.get("NURA_CACHE_TMP") \
        or environ.get("XDG_RUNTIME_DIR") or "/tmp"
    orfaos, orfaos_bytes = remover_orfaos(base_tmp, dry=dry)
    _log(["cache: %d MiB em cache Chromium/Mesa (teto %d MiB); "
          "%s %d arquivo(s), %d MiB; perfis descartaveis orfaos: "
          "%d (%d MiB)%s"
          % (antes // (1024 * 1024), teto_mb,
             "removeria" if dry else "removidos", n,
             removidos // (1024 * 1024), orfaos,
             orfaos_bytes // (1024 * 1024),
             " [dry-run]" if dry else "")], environ)
    return 0


if __name__ == "__main__":
    sys.exit(main())

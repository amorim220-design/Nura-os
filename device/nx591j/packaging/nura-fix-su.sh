#!/bin/sh
# NurArm OS — repara o caminho de recuperacao local via su.
#
# Causa confirmada no Nubia (2026-12-16): /etc/pam.d/su inexistente
# e /bin/su + /usr/bin/su sem bit setuid (-rwxr-xr-x). Sem setuid o
# su roda como dev, nao le /etc/shadow (root:shadow 0640) e falha
# com "authentication service cannot retrieve authentication info".
#
# O que faz (idempotente, chamado pelo instalador como root):
#   1. instala packaging/nura-su.pam em /etc/pam.d/su (0644), com
#      backup do anterior se existir e for diferente;
#   2. garante o bit setuid nos binarios su existentes, registrando
#      os modos anteriores no backup antes de alterar.
# Nao toca senhas nem /etc/shadow, nao da sudo geral: su continua
# exigindo a senha do root (base-auth, sem pam_permit/nullok).
#
# Variaveis (sandbox de teste; em producao o instalador roda com
# ambiente controlado via nura-update):
#   NURA_PAM_SU    destino do arquivo PAM (padrao /etc/pam.d/su)
#   NURA_SU_BINS   binarios su a conferir (padrao "/bin/su /usr/bin/su")
#   NURA_SU_BACKUP diretorio de backup (opcional)
set -e

SRC="$(cd "$(dirname "$0")" && pwd)"
PAM_SU="${NURA_PAM_SU:-/etc/pam.d/su}"
SU_BINS="${NURA_SU_BINS:-/bin/su /usr/bin/su}"
BACKUP="${NURA_SU_BACKUP:-}"

say() { echo "[nura-fix-su] $*"; }

# 1. pam.d/su
PAM_DIR="$(dirname "$PAM_SU")"
if [ -d "$PAM_DIR" ]; then
    if [ -f "$PAM_SU" ] && cmp -s "$SRC/nura-su.pam" "$PAM_SU"; then
        say "pam.d/su ja esta correto (sem alteracao)"
    else
        if [ -f "$PAM_SU" ] && [ -n "$BACKUP" ]; then
            mkdir -p "$BACKUP"
            cp -a "$PAM_SU" "$BACKUP/pam.d-su.anterior"
            say "backup do pam.d/su anterior em $BACKUP/pam.d-su.anterior"
        fi
        if [ "$(id -u)" = "0" ]; then
            install -o root -g root -m 0644 "$SRC/nura-su.pam" "$PAM_SU"
        else
            install -m 0644 "$SRC/nura-su.pam" "$PAM_SU"
        fi
        say "pam.d/su instalado em $PAM_SU (base-auth/account/password/session)"
    fi
else
    say "AVISO: $PAM_DIR nao existe; pam.d/su nao instalado"
fi

# 2. bit setuid do su (sem ele o PAM nao le o shadow)
ACHOU=0
for bin in $SU_BINS; do
    [ -f "$bin" ] || continue
    ACHOU=1
    if [ -u "$bin" ]; then
        say "$bin ja e setuid (sem alteracao)"
    else
        if [ -n "$BACKUP" ]; then
            mkdir -p "$BACKUP"
            ls -l "$bin" >> "$BACKUP/su-modos-anteriores.txt"
        fi
        chmod u+s "$bin"
        if [ -u "$bin" ]; then
            say "$bin: bit setuid restaurado"
        else
            say "ERRO: nao consegui setuid em $bin"
            exit 1
        fi
    fi
done
[ "$ACHOU" = "1" ] || say "AVISO: nenhum binario su encontrado em: $SU_BINS"
say "su local reparado (senha do root continua exigida)"

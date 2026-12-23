#!/bin/sh
# NurArm OS — instala o NURA Desktop no aparelho.
#
# ATENCAO: este script faz ALTERACOES PERSISTENTES.
# Só deve ser executado APOS AUTORIZACAO EXPLICITA do usuario.
#
# uso:  sh install-nura.sh [--dry-run]
#
# O que faz:
#   1. instala python3 + py3-cairo (+ py3-pillow opcional)
#   2. copia o codigo do NURA para /usr/share/nura (com backup da
#      instalacao anterior em /var/lib/nura/backup, se houver)
#   3. cria /etc/nura (configuracao) e /var/lib/nura (estado)
#   4. instala a unidade systemd (ou o script OpenRC), mais
#      nura-recovery, nura-test e o helper de brilho + sudoers
#      (nos dois inits: M11)
#   5. instala e habilita nura-ssh-rede (toggle SSH rede local do
#      Control Center; o sshd nasce DESLIGADO, so sobe no toggle,
#      como dev, so no IP da wlan0 -- habilitar nao abre porta) e
#      nura-game-mode (toggle Modo jogo; nasce DESLIGADO, trava
#      termica 55/60 C e bateria no servico)
#   5b. habilitacao real (CANDW 19/12/2026): quem sobe e o
#      nura.target versionado; os links .wants sao criados pelo
#      instalador em TODOS os destinos do UnitPath real (inclusive
#      nos .wants do target de boot detectado, ex.:
#      nura-wifi-test.target) e conferidos no fim (link +
#      is-enabled). Unidade de pacote fora do UnitPath
#      (bluetooth/bluealsa/dbus) e copiada para onde o boot enxerga.
#      Se o UnitPath nao inclui /etc, link nao persiste entre boots
#      e a verificacao falha alto com o remedio (imagem).
#   6. instala a config Xorg glamor+toque INERTE em
#      /usr/share/nura/xorg/ + drivers evdev/modesetting listados,
#      SEM habilitar (glamor nao entra persistente sem validacao
#      fisica; ver packaging/nura-xorg-glamor.conf)
#   6b. garante xinput (reataque do toque pos-wake) e scrot
#      (screenshot de diagnostico) e o teto do cache do Chromium
#      no overlay (nura-cache-limpeza no ExecStartPre do shell;
#      Etapa A da frente GPU estavel, 19/12/2026)
#   6c. garante o subpacote chromium-angle (libEGL/libGLESv2 do
#      ANGLE em /usr/lib/chromium; sem ele as flags ANGLE/GLES do
#      caminho GPU nao tem backend) e o cache de shaders da Mesa
#      gravavel pelo dev (~/.cache/mesa_shader_cache 0700 dev:dev,
#      mesmo teto de poda do cache do Chromium)
#   7. NAO habilita o desktop no boot (isso e um passo separado,
#      autorizado a parte)
#   8. registra tudo em /var/log/nura-install.log
#
# O que NAO faz:
#   - nao mexe no bootloader, no initramfs, no kernel nem em particoes
#   - nao altera a sessao grafica atual (X11)
#   - nao habilita a inicializacao automatica
#   - nao remove nada do sistema

set -e

usage() {
    # so builtins: validar argumento nao pode depender do PATH
    printf '%s\n' \
        'uso: sh install-nura.sh [--dry-run]' \
        '' \
        '  --dry-run   mostra o plano de instalacao e sai, sem exigir root' \
        '              e sem alterar nada.' \
        '  -h, --help  mostra esta ajuda.' \
        '' \
        'Sem argumentos, instala de verdade (exige root e autorizacao' \
        'explicita do usuario). Qualquer outro argumento aborta.'
}

# M10: argumento desconhecido aborta com uso/erro. Antes, so
# "--dry-run" exato era reconhecido e um erro de digitacao caia
# direto na instalacao real.
DRY=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            echo "ERRO: argumento desconhecido: $arg" >&2
            usage >&2
            exit 2
            ;;
    esac
done

SRC="$(cd "$(dirname "$0")/.." && pwd)"
# components/ld36 fica na raiz do repo, fora de device/nx591j.
LD36_SRC="$(cd "$SRC/../.." && pwd)/components/ld36"
DEST=/usr/share/nura
CONF=/etc/nura
STATE=/var/lib/nura
LOG=/var/log/nura-install.log
LOGGING=0
BACKUP=""

say() {
    echo "[install-nura] $*"
    if [ "$LOGGING" = "1" ]; then
        echo "[install-nura] $*" >> "$LOG" 2>/dev/null || true
    fi
}
run() {
    if [ "$DRY" = "1" ]; then
        say "(dry-run) $*"
    else
        say "executando: $*"
        "$@"
    fi
}
# Binario assumido existe? bluetoothd mora em /usr/lib/bluetooth
# no bluez do Alpine e nao aparece num command -v comum (CANDW: era
# o ausente e a conferencia antiga nem olhava para ele).
tem_binario() {
    command -v "$1" >/dev/null 2>&1 && return 0
    for dir in /usr/sbin /sbin /usr/lib/bluetooth /usr/libexec/bluetooth /usr/lib/chromium; do
        [ -x "$dir/$1" ] && return 0
    done
    return 1
}


# Origem conferida antes de qualquer alteracao (e tambem no dry-run,
# que so le): instalar de uma arvore incompleta deixaria o aparelho
# com servico apontando para arquivo inexistente.
for f in v9/src/nura_shell.py v9/src/nura_terminal.py v9/src/nura_recovery.py \
         packaging/nura-assistant packaging/assistant.json.exemplo \
         v9/src/nura_assistant.py \
         packaging/nura-recovery packaging/nura-test \
         packaging/nura-brightness packaging/nura-brightness-sudoers \
         packaging/nura-update packaging/nura-update-sudoers \
         packaging/nura-verify-update.py \
         packaging/nura-fix-su.sh packaging/nura-su.pam \
         packaging/power_broker.py packaging/nura-power \
         packaging/nura-charge-control packaging/nura-power-sudoers \
         packaging/nura-power-broker.service packaging/nura-power-broker.initd \
         packaging/nura-shell.service packaging/nura-wake.service \
         packaging/nura.target \
         packaging/nura-boot-splash.py packaging/nura-boot-splash.service \
         packaging/nura-boot-splash.initd \
         packaging/nura-ld36.service packaging/nura-ld36.initd \
         packaging/nura-tv-audio.service packaging/nura-tv-audio.initd \
         packaging/tv-audio.conf.exemplo \
         packaging/ssh_rede_service.py \
         packaging/nura-ssh-rede.service packaging/nura-ssh-rede.initd \
         packaging/game_mode_service.py \
         packaging/nura-game-mode.service packaging/nura-game-mode.initd \
         packaging/nura-shell.initd packaging/nura-xauth.py packaging/nura-xorg \
         packaging/nura-cache-limpeza.py \
         v9/src/nura_log.py \
         packaging/nura-xorg-glamor.conf; do
    if [ ! -f "$SRC/$f" ]; then
        say "ERRO: origem incompleta: falta $SRC/$f"
        exit 1
    fi
done

LD36_OK=1
for f in ld36_service.py tv_audio_service.py audio_reconnect.py \
         trial_ep0.py screen_link.py screen_adaptive.py \
         mirror.py stream.py stream_ep0.py auth.py usb_write.py \
         tv_control.py; do
    if [ ! -f "$LD36_SRC/$f" ]; then
        LD36_OK=0
    fi
done
if [ "$LD36_OK" != "1" ]; then
    say "AVISO: components/ld36 nao encontrado em $LD36_SRC; espelhamento NAO sera instalado (instale da arvore completa do repo)"
fi

# Espaco conferido ANTES de qualquer alteracao (falha real no Nubia
# em 17/12/2026: overlay em RAM de 256 MB encheu com cache do apk e
# a instalacao morreu no meio, parcial). Precisa caber a origem mais
# uma margem; sem df/du nao da para conferir e segue com aviso.
# NURA_INSTALL_FREE_KB sobrescreve a leitura (teste).
conferir_espaco() {
    livre_kb="${NURA_INSTALL_FREE_KB:-}"
    if [ -z "$livre_kb" ]; then
        if command -v df >/dev/null 2>&1 && command -v awk >/dev/null 2>&1; then
            livre_kb=$(df -Pk / 2>/dev/null | awk 'NR==2 {print $4}')
        fi
    fi
    case "$livre_kb" in
        ''|*[!0-9]*)
            say "AVISO: nao consegui ler o espaco livre; seguindo sem conferir"
            return 0 ;;
    esac
    origem_kb=0
    if command -v du >/dev/null 2>&1 && command -v awk >/dev/null 2>&1; then
        origem_kb=$(du -sk "$SRC" "$LD36_SRC" 2>/dev/null | awk '{s+=$1} END {print s+0}')
    fi
    necessario_kb=$((origem_kb + 32768))
    if [ "$livre_kb" -lt "$necessario_kb" ]; then
        say "ERRO: espaco livre insuficiente: ${livre_kb} KB livres, precisa de ~${necessario_kb} KB (origem + margem). Nada foi alterado; libere espaco (ex.: cache do apk) e rode de novo."
        exit 1
    fi
    say "espaco livre OK: ${livre_kb} KB (precisa de ~${necessario_kb} KB)"
}
conferir_espaco

# apk de lista: um nome errado/ausente no repo nao pode derrubar a
# transacao inteira (CANDW/CI: lista TV+som com subpacote -systemd
# inexistente num repo = bluetoothd nunca instalava). Tenta a lista;
# se falhar, instala um a um e diz qual ficou de fora. Retorna 0 so
# se todos entraram; quem chama decide aviso vs falha alta final.
apk_instala_lista() {
    if apk add --no-cache "$@"; then
        return 0
    fi
    say "AVISO: apk da lista falhou ($*); tentando um a um"
    _apk_falhas=""
    for _pkg in "$@"; do
        apk add --no-cache "$_pkg" || _apk_falhas="$_apk_falhas $_pkg"
    done
    if [ -n "$_apk_falhas" ]; then
        say "AVISO: pacotes que nao instalaram:$_apk_falhas"
        return 1
    fi
    return 0
}


# UnitPath real do systemd (achado no Nubia em 17/12/2026): a build
# do aparelho tem UnitPath apenas /run/nura/units, entao unidade
# copiada para /etc/systemd/system nunca e encontrada ("Unit
# nura-ld36.service does not exist", mesmo com daemon-reload).
# Detecta o caminho que o systemd enxerga e instala as unidades
# NURA tambem/primeiro nele, mantendo /etc/systemd/system para
# builds padrao e persistencia. NURA_INSTALL_UNITPATH sobrescreve
# a leitura (teste, como NURA_INSTALL_FREE_KB).
UNIT_DESTINOS="/etc/systemd/system"
UNIT_PRIMARIO="/etc/systemd/system"
# /etc no UnitPath = link .wants em /etc persiste e e enxergado.
# Sem isso (CANDW: UnitPath so /run/nura/units) link em /etc e
# invisivel e link em /run morre no reboot: falha alto no fim.
UNITPATH_TEM_ETC=1
SYSTEMD_PRESENTE=0
[ -d /run/systemd/system ] && SYSTEMD_PRESENTE=1
detectar_unitpath() {
    bruto="${NURA_INSTALL_UNITPATH:-}"
    if [ -z "$bruto" ] && [ "$SYSTEMD_PRESENTE" = "1" ] && \
       command -v systemctl >/dev/null 2>&1; then
        bruto=$(systemctl show -p UnitPath --value 2>/dev/null || true)
    fi
    [ -n "$bruto" ] || return 0
    SYSTEMD_PRESENTE=1
    UNITPATH_TEM_ETC=0
    for dir in $bruto; do
        [ "$dir" = "/etc/systemd/system" ] && UNITPATH_TEM_ETC=1
    done
    for dir in $bruto; do
        case "$dir" in
            /*) ;;
            *) continue ;;
        esac
        case "$dir" in
            *..*) continue ;;
            /etc/systemd/system|/run/systemd/system|\
            /usr/local/lib/systemd/system|/usr/lib/systemd/system|\
            /lib/systemd/system)
                continue ;;
            # Diretorios internos do systemd padrao (control/transient/
            # generator/attached): nao sao destino de instalacao.
            # Sem isto, num systemd comum o "customizado" detectado
            # era /etc/systemd/system.control.
            /etc/systemd/system.control|/run/systemd/system.control|\
            /run/systemd/transient|/run/systemd/generator|\
            /run/systemd/generator.early|/run/systemd/generator.late|\
            /etc/systemd/system.attached|/run/systemd/system.attached)
                continue ;;
        esac
        # Primeiro caminho nao padrao: e onde esta build enxerga
        # as unidades. Instala nele primeiro e tambem no padrao.
        UNIT_PRIMARIO="$dir"
        UNIT_DESTINOS="$dir /etc/systemd/system"
        say "systemd UnitPath customizado detectado: $bruto"
        say "unidades NURA serao instaladas em: $UNIT_DESTINOS"
        return 0
    done
    say "systemd UnitPath: $bruto (destino padrao /etc/systemd/system)"
}
detectar_unitpath

# Target de boot real (CANDW: PID1 --unit=nura-wifi-test.target;
# multi-user.target nunca alcancado, .wants dele nao valem nada).
# NURA_INSTALL_BOOT_TARGET sobrescreve a leitura (teste).
BOOT_TARGET=""
detectar_boot_target() {
    BOOT_TARGET="${NURA_INSTALL_BOOT_TARGET:-}"
    # PATH minimo (dry-run de teste) nao pode matar o instalador:
    # so le o cmdline se as ferramentas existirem.
    if [ -z "$BOOT_TARGET" ] && [ -r /proc/1/cmdline ] && \
       command -v tr >/dev/null 2>&1 && command -v sed >/dev/null 2>&1 && \
       command -v head >/dev/null 2>&1; then
        BOOT_TARGET=$(tr '\0' '\n' < /proc/1/cmdline 2>/dev/null | \
            sed -n 's/^--unit=//p' | head -n 1)
    fi
    if [ -z "$BOOT_TARGET" ] && [ "$SYSTEMD_PRESENTE" = "1" ] && \
       command -v systemctl >/dev/null 2>&1; then
        BOOT_TARGET=$(systemctl get-default 2>/dev/null || true)
    fi
    # So nome de unidade simples vira caminho .wants (sem / nem ..).
    case "$BOOT_TARGET" in
        *.target)
            case "$BOOT_TARGET" in
                *[!a-zA-Z0-9@_.-]*|*..*) BOOT_TARGET="" ;;
            esac
            ;;
        *) BOOT_TARGET="" ;;
    esac
    if [ -n "$BOOT_TARGET" ]; then
        say "target de boot detectado: $BOOT_TARGET"
    fi
}
detectar_boot_target
# Persistencia da habilitacao: primario em /run (tmpfs) sem /etc no
# UnitPath = nenhum link criado aqui sobrevive ao reboot. O
# instalador faz o que da (links em todos os destinos) e a
# verificacao final falha alto: corrigir e da imagem (UnitPath com
# /etc/systemd/system ou nura.target no que popula /run/nura/units).
BOOT_PERSISTE=1
case "$UNIT_PRIMARIO" in
    /run/*)
        if [ "$UNITPATH_TEM_ETC" != "1" ]; then
            BOOT_PERSISTE=0
            say "AVISO: UnitPath sem /etc/systemd/system e primario em $UNIT_PRIMARIO (tmpfs): links .wants NAO persistem entre boots; a verificacao final vai falhar alto ate a imagem corrigir o UnitPath ou popular $UNIT_PRIMARIO com nura.target + links"
        fi
        ;;
esac

# M10: dry-run nao exige root e nao escreve nada (nem o log).
if [ "$DRY" = "1" ]; then
    say "=== dry-run: plano de instalacao ==="
    run apk add --no-cache python3 py3-cairo
    run apk add --no-cache xf86-input-evdev xf86-video-modesetting
    say "(dry-run) TV + som: apk add --no-cache pulseaudio pulseaudio-utils bluez bluez-systemd bluez-alsa bluez-alsa-systemd bluez-alsa-utils alsa-utils alsa-utils-systemd alsa-plugins-pulse (falha = aviso, video segue)"
    say "(dry-run) voz Jarvis: apk add --no-cache alsa-utils espeak-ng (falha = aviso; whisper/piper e modelos sao opcionais do dono; sem PCM fisico a voz segue indisponivel)"
    say "(dry-run) SSH rede local: apk add --no-cache openssh se nao houver sshd/sshd.pam/ssh-keygen (falha = aviso, toggle mostra bloqueado)"
    say "(dry-run) ferramentas assumidas: apk add --no-cache xset util-linux iw xinput scrot se ausentes (rfkill mora no util-linux) (xset = blank sob controle NurArm; rfkill/iw = cartoes Wi-Fi/Bluetooth; xinput = reataque do toque pos-wake; scrot = screenshot de diagnostico, ~20 KiB no Alpine, ffmpeg nao cabe no overlay)"
    say "(dry-run) captura/navegador assumidos: apk add --no-cache chromium chromium-angle libx11 libxext alsa-lib gstreamer gst-plugins-base gst-plugins-bad so do que faltar (ja presentes na imagem = apk pulado; chromium-angle = libEGL/libGLESv2 do ANGLE em /usr/lib/chromium, backend das flags ANGLE/GLES)"
    say "(dry-run) verificacao final confere binarios/libs assumidos (bluetoothd bluetoothctl bluealsad pulseaudio parec xset ssh-keygen rfkill iw xinput scrot chromium ANGLE libEGL/libGLESv2 libX11 libXext GStreamer/openh264) e falha alto listando o que falta, com o pacote"
    run mkdir -p "$DEST" "$CONF" "$STATE/backup"
    say "(dry-run) backup da instalacao anterior em $STATE/backup (se houver)"
    run cp -r "$SRC/v9/src" "$DEST/"
    if [ "$LD36_OK" = "1" ]; then
        run cp -r "$LD36_SRC" "$DEST/ld36"
    else
        say "(dry-run) LD36 pulado: fonte ausente (ver AVISO acima)"
    fi
    if [ -d "$SRC/v9/desktop/wake" ]; then
        run cp "$SRC/v9/desktop/wake/wake.py" "$DEST/desktop/wake/"
    fi
    if [ "$SYSTEMD_PRESENTE" = "1" ]; then
        say "(dry-run) systemd: nura-shell.service + nura-wake.service + nura-power-broker.service + nura-boot-splash.service em $UNIT_DESTINOS (NAO habilitados; splash cedo da inicializacao limpa)"
        if [ "$LD36_OK" = "1" ]; then
            say "(dry-run) systemd: nura-ld36.service em $UNIT_DESTINOS, daemon-reload e HABILITADO (botao Espelhar na TV persistente)"
            say "(dry-run) systemd: nura-tv-audio.service em $UNIT_DESTINOS e HABILITADO (cartao TV + som; sem receptor em $CONF/tv-audio.conf o som fica indisponivel)"
        else
            say "(dry-run) systemd: nura-ld36/nura-tv-audio NAO instalados (fonte ausente)"
        fi
        say "(dry-run) systemd: nura-ssh-rede.service em $UNIT_DESTINOS e HABILITADO (toggle SSH rede local; sshd DESLIGADO ate o toggle, como dev, so wlan0:2222)"
        say "(dry-run) systemd: nura-game-mode.service em $UNIT_DESTINOS e HABILITADO (toggle Modo jogo; DESLIGADO ate o toggle, trava termica 55/60 C)"
        say "(dry-run) systemd: nura.target (quem sobe, versionado) em $UNIT_DESTINOS; links .wants criados em cada destino: habilitados em nura.target.wants + multi-user.target.wants, nura-wake em nura-shell.service.wants (wake segue o shell)"
        case "$BOOT_TARGET" in
            ''|multi-user.target|nura.target)
                say "(dry-run) systemd: target de boot ${BOOT_TARGET:-padrao}; nura.target ligado em multi-user.target.wants" ;;
            *)
                say "(dry-run) systemd: target de boot $BOOT_TARGET (nao e multi-user): nura.target ligado em $BOOT_TARGET.wants em cada destino, senao nada sobe" ;;
        esac
        if [ "$BOOT_PERSISTE" != "1" ]; then
            say "(dry-run) AVISO: habilitacao NAO persiste entre boots neste UnitPath (ver aviso acima); instalacao real falha alto na verificacao"
        fi
        say "(dry-run) systemd: bluetooth.service/bluealsa.service/dbus copiados dos diretorios padrao para $UNIT_DESTINOS se o systemd nao os encontrar (not-found fora do UnitPath), depois habilitados"
    else
        say "(dry-run) OpenRC: nura-shell em /etc/init.d (NAO habilitado); nura-ld36 e nura-tv-audio no runlevel default se a fonte estiver presente"
        say "(dry-run) OpenRC: nura-ssh-rede no runlevel default (sshd DESLIGADO ate o toggle)"
        say "(dry-run) OpenRC: nura-game-mode no runlevel default (DESLIGADO ate o toggle)"
    fi
    run install -o root -g root -m 0755 "$SRC/packaging/nura-assistant" /usr/bin/nura-assistant
    say "(dry-run) assistente: exemplo de config em $CONF/assistant.json.exemplo (chave real fica em ~/.config/nura/assistant.json 0600, fora do repo)"
    say "(dry-run) TV + som: exemplo em $CONF/tv-audio.conf.exemplo; config real $CONF/tv-audio.conf NUNCA sobrescrita"
    run install -o root -g root -m 0755 "$SRC/packaging/nura-recovery" /usr/bin/nura-recovery
    run install -o root -g root -m 0755 "$SRC/packaging/nura-test" /usr/bin/nura-test
    run install -o root -g root -m 0755 "$SRC/packaging/nura-brightness" /usr/bin/nura-brightness
    run install -o root -g root -m 0440 "$SRC/packaging/nura-brightness-sudoers" /etc/sudoers.d/nura-brightness
    run install -o root -g root -m 0755 "$SRC/packaging/nura-update" /usr/bin/nura-update
    run install -o root -g root -m 0755 "$SRC/packaging/nura-verify-update.py" /usr/bin/nura-verify-update
    say "(dry-run) assinatura: chave publica de packaging/update-signing.pub pinada em $CONF/update-signing.pub SOMENTE se ainda nao houver uma; chave ja pinada NUNCA e sobrescrita pelo instalador"
    run install -o root -g root -m 0440 "$SRC/packaging/nura-update-sudoers" /etc/sudoers.d/nura-update
    run install -o root -g root -m 0644 "$SRC/packaging/power_broker.py" "$DEST/power_broker.py"
    run install -o root -g root -m 0644 "$SRC/packaging/ssh_rede_service.py" "$DEST/ssh_rede_service.py"
    run install -o root -g root -m 0644 "$SRC/packaging/game_mode_service.py" "$DEST/game_mode_service.py"
    run install -o root -g root -m 0644 "$SRC/packaging/nura-cache-limpeza.py" "$DEST/nura-cache-limpeza.py"
    say "(dry-run) cache Chromium/Mesa: teto de 64 MiB podado no ExecStartPre do nura-shell (so diretorios de cache, incl. ~/.cache/mesa_shader_cache; saves/dados do dono intactos; Chromium rodando = pula)"
    say "(dry-run) cache Mesa: /home/dev/.cache/mesa_shader_cache garantido dev:dev 0700 (symlink nao e seguido; conteudo e cache, chown recursivo so nele)"
    run install -o root -g root -m 0644 "$SRC/v9/src/nura_log.py" "$DEST/nura_log.py"
    say "(dry-run) log proprio por servico: nura_log.py tambem em $DEST/ld36/ (journal do aparelho nao sobe; /run/nura/<servico>.log 0640 grupo dev)"
    say "(dry-run) docs apontadas pelas unidades (MODO-JOGO/SSH-REDE-LOCAL/BROKER-ENERGIA/API-NURA) copiadas da raiz do repo para $DEST/docs/"
    say "(dry-run) avatar/wallpaper decodificados do .b64 na instalacao (runtime nao decodifica a cada boot)"
    say "(dry-run) voz Jarvis: apk add --no-cache alsa-utils espeak-ng (falha = aviso; whisper/piper e modelos sao opcionais do dono; sem PCM fisico a voz segue indisponivel)"
    say "(dry-run) SSH rede local: estado em $STATE/ssh-rede (0700 dev, chave de host propria); /home/dev/.ssh garantido dev:dev 0700; authorized_keys NUNCA criado nem sobrescrito"
    say "(dry-run) DRI: dev nos grupos video/render; nura-xorg concede video 0660 em /dev/dri/card* e renderD* no boot (sem udev nesta build)"
    run install -o root -g root -m 0755 "$SRC/packaging/nura-power" /usr/bin/nura-power
    run install -o root -g root -m 0755 "$SRC/packaging/nura-charge-control" /usr/bin/nura-charge-control
    run install -o root -g root -m 0440 "$SRC/packaging/nura-power-sudoers" /etc/sudoers.d/nura-power
    say "(dry-run) broker de energia: unidade nura-power-broker instalada em $UNIT_DESTINOS (NAO habilitada)"
    run install -o root -g root -m 0644 "$SRC/packaging/nura-xauth.py" "$DEST/nura-xauth.py"
    run install -o root -g root -m 0755 "$SRC/packaging/nura-xorg" /usr/bin/nura-xorg
    say "(dry-run) Xorg A4: cookie de sessao em /run/nura/xauthority (0600 dev), wrapper /usr/bin/nura-xorg com -auth, sem -ac"
    run install -o root -g root -m 0644 "$SRC/packaging/nura-xorg-glamor.conf" "$DEST/xorg/nura-xorg-glamor.conf"
    say "(dry-run) glamor+toque: config INERTE em $DEST/xorg/ (fora de qualquer diretorio que o Xorg le sozinho), drivers xf86-input-evdev + xf86-video-modesetting listados, NAO habilitado por padrao"
    say "(dry-run) su local: instalar /etc/pam.d/su (base-*) e garantir setuid de /bin/su e /usr/bin/su, com backup"
    say "(dry-run) log da instalacao real: $LOG"
    say ""
    say "dry-run: nenhuma alteracao foi feita."
    say "para instalar de verdade, rode sem --dry-run (como root)."
    exit 0
fi

[ "$(id -u)" = "0" ] || { say "ERRO: precisa de root (ou use --dry-run)"; exit 1; }

# M10: o log prometido passa a ser escrito de verdade.
if : >> "$LOG" 2>/dev/null; then
    chmod 0600 "$LOG" 2>/dev/null || true
    LOGGING=1
else
    say "AVISO: nao consegui escrever $LOG; seguindo sem log em arquivo"
fi
# set -e sem trap deixava instalacao parcial silenciosa: pelo menos
# registra a interrupcao (e onde esta o backup) no log e no terminal.
trap 'rc=$?; if [ "$rc" -ne 0 ]; then say "ERRO: instalacao interrompida (exit $rc); pode estar parcial.${BACKUP:+ Backup da instalacao anterior em $BACKUP}"; fi' EXIT
say "=== install-nura iniciado em $(date '+%Y-%m-%d %H:%M:%S') (origem: $SRC) ==="

say "=== 1/5  simulando as dependencias de pacotes ==="
if command -v apk >/dev/null 2>&1; then
    apk add --simulate python3 py3-cairo 2>&1 | sed 's/^/    /' || true
    say "--- conferindo o tamanho total do download:"
    apk add --simulate python3 py3-cairo 2>&1 | grep -iE 'OK:|MB' | tail -3 || true
else
    say "ERRO: apk nao encontrado (rode dentro do aparelho)"
    exit 1
fi

say "=== 2/5  instalando os pacotes ==="
# --no-cache: o cache do apk encheu o overlay em RAM de 256 MB no
# Nubia (17/12/2026). E se python3+cairo ja existem, nao baixa nada.
if python3 -B -c 'import cairo' >/dev/null 2>&1; then
    say "python3 + py3-cairo ja presentes; apk pulado"
else
    apk add --no-cache python3 py3-cairo
fi
# Drivers da sessao glamor+toque (config inerte, nao habilitada):
# evdev e o toque explicito do ServerLayout; modesetting e o DDX do
# glamor (no Alpine vem do xorg-server, que o fornece). Ja presentes
# = nao baixa nada. Falha aqui NAO derruba a instalacao do desktop:
# a config continua inerte e o aviso fica alto no log e no resumo.
GLAMOR_DRIVER_OK=1
if [ -f /usr/lib/xorg/modules/input/evdev_drv.so ] && \
   [ -f /usr/lib/xorg/modules/drivers/modesetting_drv.so ]; then
    say "drivers evdev + modesetting ja presentes; apk pulado"
elif apk add --no-cache xf86-input-evdev xf86-video-modesetting; then
    say "drivers instalados: xf86-input-evdev xf86-video-modesetting (glamor continua NAO habilitado)"
else
    GLAMOR_DRIVER_OK=0
    say "AVISO: nao consegui instalar xf86-input-evdev/xf86-video-modesetting (offline ou repo sem os pacotes); config glamor instalada inerte, sessao glamor NAO pronta ate os drivers existirem"
fi

# TV + som: pacotes do caminho provado (PulseAudio isolado +
# BlueALSA A2DP). Nome certo no Alpine e bluez-alsa, nao bluealsa;
# parec vive em pulseaudio-utils (CANDV 19/12/2026: sem ele o rele
# quebra mesmo com pulseaudio presente).
# Falha (offline) nao derruba o desktop nem o video: aviso alto e o
# cartao mostra som indisponivel.
TV_AUDIO_PKG_OK=1
# CANDW: bluetoothd ausente com pulseaudio/bluealsad/parec presentes
# pulava o apk e o Bluetooth nunca existia. Conferencia completa.
if tem_binario pulseaudio && tem_binario bluealsad && tem_binario parec && \
   tem_binario bluetoothd && tem_binario bluetoothctl; then
    say "pacotes TV + som ja presentes (incl. bluetoothd); apk pulado"
elif apk_instala_lista pulseaudio pulseaudio-utils bluez bluez-systemd bluez-alsa bluez-alsa-systemd bluez-alsa-utils alsa-utils alsa-utils-systemd alsa-plugins-pulse; then
    say "pacotes TV + som instalados: pulseaudio pulseaudio-utils bluez bluez-alsa alsa-utils"
else
    TV_AUDIO_PKG_OK=0
    say "AVISO: nao consegui instalar pacotes TV + som (offline ou repo); espelhamento de video segue, som indisponivel ate os pacotes existirem"
fi

# Voz do Jarvis: arecord/aplay + espeak-ng locais. whisper-cli e
# piper (com modelos pt-BR em ~/.local/share/nura/) sao opcionais do
# dono. Pacote nao cria PCM: sem placa ALSA no kernel/ADSP, o
# diagnostico (nura-assistant --voz-diagnostico) diz indisponivel.
VOZ_PKG_OK=1
if command -v arecord >/dev/null 2>&1 && command -v espeak-ng >/dev/null 2>&1; then
    say "pacotes de voz ja presentes; apk pulado"
elif apk add --no-cache alsa-utils espeak-ng; then
    say "pacotes de voz instalados: alsa-utils espeak-ng"
else
    VOZ_PKG_OK=0
    say "AVISO: nao consegui instalar pacotes de voz (offline ou repo); Jarvis segue por texto"
fi

# SSH rede local: precisa de um sshd (o de fabrica ja existe no
# Nubia, sshd.pam). Falha (offline) nao derruba nada: o toggle
# mostra bloqueado/sem-sshd ate o pacote existir.
SSH_REDE_PKG_OK=1
# ssh-keygen tambem: sem ele o servico nao gera a chave de host e o
# toggle morre no uso, nao na instalacao (item instalador).
if { [ -x /usr/sbin/sshd ] || [ -x /usr/sbin/sshd.pam ]; } && \
   tem_binario ssh-keygen; then
    say "sshd + ssh-keygen ja presentes; apk pulado (SSH rede local)"
elif apk add --no-cache openssh; then
    say "pacote instalado: openssh (SSH rede local)"
else
    SSH_REDE_PKG_OK=0
    say "AVISO: nao consegui instalar openssh (offline ou repo); toggle SSH rede local fica bloqueado ate o sshd existir"
fi

# Ferramentas pequenas assumidas pelo codigo: xset (blank sob
# controle NurArm, sem ele o DPMS padrao mata o toque -- CANDW),
# rfkill/iw (cartoes Wi-Fi/Bluetooth do Control Center), xinput
# (reataque do toque pos-wake do PR #49 chama `xinput enable` e o
# binario nao existia no aparelho) e scrot (screenshot de
# diagnostico da Etapa A GPU: pacote Alpine community ~20 KiB;
# ffmpeg e pesado demais para o overlay de 256 MB).
FERRAMENTAS_PKG_OK=1
if tem_binario xset && tem_binario rfkill && tem_binario iw && \
   tem_binario xinput && tem_binario scrot; then
    say "xset + rfkill + iw + xinput + scrot ja presentes; apk pulado"
elif apk_instala_lista xset util-linux iw xinput scrot; then
    say "pacotes instalados: xset util-linux (rfkill) iw xinput scrot"
else
    FERRAMENTAS_PKG_OK=0
    say "AVISO: nao consegui instalar xset/rfkill/iw/xinput/scrot (offline ou repo); a verificacao final vai falhar alto listando o que falta"
fi

# Captura LD36 + navegador assumidos: chromium (Game Hub/ports
# web), chromium-angle (backend ANGLE das flags --use-gl=angle
# --use-angle=gles-egl do caminho GPU; no Alpine edge e subpacote
# separado com libEGL.so/libGLESv2.so em /usr/lib/chromium, e so
# conferir o binario chromium nao provava que ele existia --
# investigacao WebGL preto 19/12/2026), libX11/libXext (captura
# X11), alsa-lib e GStreamer com openh264enc (encode do
# espelhamento). Na imagem do aparelho ja existem e o apk e
# pulado; em ambiente limpo (Alpine descartavel do CI) instala o
# que falta. Offline/sem pacote: aviso alto e a verificacao final
# falha listando cada falta (item 10 CANDW) -- ausencia vira erro
# de instalacao, nao surpresa no uso. Imagem antiga onde as libs
# ANGLE ainda moram no pacote chromium: libs presentes = apk do
# subpacote pulado, sem exigir pacote que o repo nao tem.
CAPTURA_PKGS=""
tem_binario chromium || CAPTURA_PKGS="$CAPTURA_PKGS chromium"
if [ ! -e /usr/lib/chromium/libEGL.so ] || \
   [ ! -e /usr/lib/chromium/libGLESv2.so ]; then
    CAPTURA_PKGS="$CAPTURA_PKGS chromium-angle"
fi
[ -e /usr/lib/libX11.so.6 ] || CAPTURA_PKGS="$CAPTURA_PKGS libx11"
[ -e /usr/lib/libXext.so.6 ] || CAPTURA_PKGS="$CAPTURA_PKGS libxext"
[ -e /usr/lib/libasound.so.2 ] || CAPTURA_PKGS="$CAPTURA_PKGS alsa-lib"
[ -e /usr/lib/libgstreamer-1.0.so.0 ] || CAPTURA_PKGS="$CAPTURA_PKGS gstreamer"
[ -e /usr/lib/libgstapp-1.0.so.0 ] || CAPTURA_PKGS="$CAPTURA_PKGS gst-plugins-base"
if [ ! -e /usr/lib/gstreamer-1.0/libgstopenh264.so ] && \
   [ ! -e /usr/libexec/gstreamer-1.0/libgstopenh264.so ]; then
    CAPTURA_PKGS="$CAPTURA_PKGS gst-plugins-bad"
fi
if [ -z "$CAPTURA_PKGS" ]; then
    say "captura/navegador ja presentes (chromium, ANGLE libEGL/libGLESv2, libX11, GStreamer/openh264); apk pulado"
elif apk_instala_lista $CAPTURA_PKGS; then
    say "pacotes de captura/navegador instalados:$CAPTURA_PKGS"
else
    say "AVISO: nao consegui instalar captura/navegador ($CAPTURA_PKGS); a verificacao final vai falhar alto listando o que falta"
fi

say "=== 3/5  copiando o codigo ==="
mkdir -p "$DEST" "$CONF" "$STATE/backup"
# C1: o servico roda como dev (nunca root). Estado gravavel so por ele;
# configuracao legivel por ele, escrita continua do root/instalador.
# Em ambiente limpo (ex.: Alpine descartavel do CI) a conta pode nao
# existir ainda: cria grupo/usuario de sistema, sem home nem login.
getent group dev >/dev/null 2>&1 || addgroup -S dev
id dev >/dev/null 2>&1 || adduser -S -D -H -G dev dev
chown dev:dev "$STATE" "$STATE/backup"
chmod 0750 "$STATE" "$STATE/backup"
# SSH rede local: chave de host + config gerada vivem aqui, so dev.
mkdir -p "$STATE/ssh-rede"
chown dev:dev "$STATE/ssh-rede"
chmod 0700 "$STATE/ssh-rede"
# Diretorio de privilege separation do sshd filho (sem ele o sshd
# morre na largada; o caminho e compile-time e varia por build).
mkdir -p /var/empty /run/sshd
chown root:dev "$CONF"
chmod 0750 "$CONF"
# grupos minimos do shell: video (fb0 e nos DRI via nura-xorg),
# render (renderD128), input (toque), audio (amixer)
for g in video render input audio; do
    getent group "$g" >/dev/null 2>&1 || addgroup -S "$g" 2>/dev/null || true
    addgroup dev "$g" 2>/dev/null || true
done
# CANDW: rfkill sem permissao para dev. Grupos do sistema (bluetooth
# do bluez, netdev do /dev/rfkill) so se ja existirem -- criar grupo
# vazio nao concede dispositivo nenhum.
for g in bluetooth netdev; do
    if getent group "$g" >/dev/null 2>&1; then
        addgroup dev "$g" 2>/dev/null || true
    fi
done
# Cache de shaders da Mesa (caminho ANGLE/GLES do Chromium): em
# sessao com HOME do dev (perfil padrao/manual) o processo GPU
# escreve em ~/.cache/mesa_shader_cache; na janela embutida
# (navegador/jogo) HOME e o perfil descartavel e esse cache
# nasce/morre com ele. Se o diretorio nasceu de uma sessao
# como root, o dev nao escreve e cada shader recompila (ou o
# backend degrada) sem erro claro no desktop. Garante o diretorio
# dev:dev 0700; o conteudo e cache puro, entao o chown recursivo
# fica restrito a ele. Symlink em qualquer nivel nao e seguido
# (nao virar chown de alvo fora do HOME): avisa e a verificacao
# final falha alto. Sem /home/dev (ambiente limpo de CI) nao cria
# HOME alheio: o aparelho tem o HOME do dev.
MESA_CACHE=/home/dev/.cache/mesa_shader_cache
if [ -d /home/dev ] && [ ! -L /home/dev ]; then
    if [ -L /home/dev/.cache ] || [ -L "$MESA_CACHE" ]; then
        say "AVISO: $MESA_CACHE (ou ~/.cache) e symlink; nao sigo nem corrijo permissao de alvo fora do HOME"
    elif { [ -e /home/dev/.cache ] && [ ! -d /home/dev/.cache ]; } || \
         { [ -e "$MESA_CACHE" ] && [ ! -d "$MESA_CACHE" ]; }; then
        # Arquivo no lugar do diretorio: nao apago dado do dono para
        # forcar; a verificacao final falha alto nomeando o caminho.
        say "AVISO: $MESA_CACHE (ou ~/.cache) existe e nao e diretorio; nao apago nem substituo"
    elif mkdir -p "$MESA_CACHE" && \
         chown dev:dev /home/dev/.cache && \
         chmod 0700 /home/dev/.cache && \
         chown -R dev:dev "$MESA_CACHE" && \
         chmod 0700 "$MESA_CACHE"; then
        # ~/.cache em si: dono dev e travessia so dele, sem recursao
        # (outros caches do dono nao sao tocados).
        say "cache Mesa: $MESA_CACHE dev:dev 0700 (poda no mesmo teto do cache do Chromium)"
    else
        say "AVISO: nao consegui garantir $MESA_CACHE dev:dev 0700; a verificacao final vai falhar alto"
    fi
else
    say "cache Mesa: /home/dev ausente ou symlink; diretorio nao criado (aparelho tem HOME do dev)"
fi
# Coleta 23/12/2026: /home/dev/.ssh nem existia, entao a chave do
# Termius nao tinha onde entrar. Garante so o diretorio dev:dev
# 0700; authorized_keys NUNCA e criado nem sobrescrito (a chave e
# do dono). Symlink nao e seguido, mesmo criterio do cache Mesa.
if [ -d /home/dev ] && [ ! -L /home/dev ]; then
    if [ -L /home/dev/.ssh ]; then
        say "AVISO: /home/dev/.ssh e symlink; nao sigo nem corrijo permissao de alvo fora do HOME"
    elif [ -e /home/dev/.ssh ] && [ ! -d /home/dev/.ssh ]; then
        say "AVISO: /home/dev/.ssh existe e nao e diretorio; nao apago nem substituo"
    elif mkdir -p /home/dev/.ssh && \
         chown dev:dev /home/dev/.ssh && \
         chmod 0700 /home/dev/.ssh; then
        say "ssh: /home/dev/.ssh dev:dev 0700 (authorized_keys nao criado)"
    else
        say "AVISO: nao consegui garantir /home/dev/.ssh dev:dev 0700"
    fi
else
    say "ssh: /home/dev ausente ou symlink; .ssh nao criado (aparelho tem HOME do dev)"
fi
# M10: backup do que sera sobrescrito, antes de sobrescrever.
if [ -d "$DEST/src" ]; then
    BACKUP="$STATE/backup/pre-install-$(date +%Y%m%d%H%M%S)"
    mkdir -p "$BACKUP"
    cp -a "$DEST/src" "$BACKUP/" 2>/dev/null || true
    if [ -d "$DEST/desktop" ]; then
        cp -a "$DEST/desktop" "$BACKUP/" 2>/dev/null || true
    fi
    if [ -d "$DEST/ld36" ]; then
        cp -a "$DEST/ld36" "$BACKUP/" 2>/dev/null || true
    fi
    for f in /usr/bin/nura-recovery /usr/bin/nura-test \
             /usr/bin/nura-brightness \
             /etc/systemd/system/nura-shell.service \
             /etc/systemd/system/nura-wake.service \
             /etc/systemd/system/nura.target \
             /etc/systemd/system/nura-ld36.service /etc/init.d/nura-ld36 \
             /etc/systemd/system/nura-tv-audio.service /etc/init.d/nura-tv-audio \
             /etc/systemd/system/nura-ssh-rede.service /etc/init.d/nura-ssh-rede \
             /etc/systemd/system/nura-game-mode.service /etc/init.d/nura-game-mode \
             /etc/init.d/nura-shell \
             /etc/sudoers.d/nura-brightness \
             /usr/bin/nura-update /etc/sudoers.d/nura-update \
             /usr/bin/nura-power /usr/bin/nura-charge-control \
             /etc/sudoers.d/nura-power \
             /etc/systemd/system/nura-power-broker.service \
             /etc/init.d/nura-power-broker \
             /etc/pam.d/su /usr/bin/nura-xorg \
             "$DEST/xorg/nura-xorg-glamor.conf"; do
        if [ -f "$f" ]; then
            cp -a "$f" "$BACKUP/" 2>/dev/null || true
        fi
    done
    # Unidades no UnitPath customizado (ex.: /run/nura/units) tambem
    # entram no backup, em subpasta para nao colidir com as de /etc.
    if [ "$UNIT_PRIMARIO" != "/etc/systemd/system" ]; then
        mkdir -p "$BACKUP/unitpath-custom"
        for unidade in nura-shell.service nura-wake.service nura-boot-splash.service nura.target \
                       nura-ld36.service nura-tv-audio.service nura-ssh-rede.service nura-game-mode.service nura-power-broker.service; do
            if [ -f "$UNIT_PRIMARIO/$unidade" ]; then
                cp -a "$UNIT_PRIMARIO/$unidade" \
                    "$BACKUP/unitpath-custom/" 2>/dev/null || true
            fi
        done
    fi
    chown -R dev:dev "$BACKUP" 2>/dev/null || true
    say "backup da instalacao anterior em $BACKUP"
fi
cp -r "$SRC/v9/src" "$DEST/"
# LD36 persistente: servico + sessao + botao. Antes o espelhamento
# so existia em RAM e sumia ao reiniciar.
if [ "$LD36_OK" = "1" ]; then
    mkdir -p "$DEST/ld36"
    cp "$LD36_SRC"/*.py "$LD36_SRC/README.md" "$DEST/ld36/"
    chmod 0755 "$DEST/ld36/ld36_service.py" "$DEST/ld36/tv_audio_service.py"
fi
# wake (blank/acordar): o desktop supervisiona o processo; a unidade
# systemd e alternativa para quem sobe o shell por servico.
if [ -d "$SRC/v9/desktop/wake" ]; then
    mkdir -p "$DEST/desktop/wake"
    cp "$SRC/v9/desktop/wake/wake.py" "$SRC/v9/desktop/wake/README.md" "$DEST/desktop/wake/"
fi
# M11: o desktop X11 (v9/desktop) tambem faz parte do aparelho; sem
# ele o instalado nao reproduz a arvore do dispositivo. O broker de
# energia (A2) entrou no repo: power_broker.py + helpers + sudoers.
if [ -f "$SRC/v9/desktop/desktop.py" ]; then
    mkdir -p "$DEST/desktop"
    cp "$SRC/v9/desktop/desktop.py" "$DEST/desktop/"
    chmod 0755 "$DEST/desktop/desktop.py"
fi
# Papel de parede: remove PNG antigo instalado (NURA) para nao vencer
# o asset NurArm .b64 na busca do shell (foto de 17/12/2026).
rm -f "$DEST/assets/wallpaper/neon-reference.png" \
      "$DEST/assets/wallpaper/neon-reference.png.b64"
[ -d "$SRC/assets" ] && cp -r "$SRC/assets" "$DEST/"
[ -d "$SRC/docs" ] && cp -r "$SRC/docs" "$DEST/"
# Documentation=file:/usr/share/nura/docs/... das unidades aponta
# para docs da RAIZ do repo (MODO-JOGO, SSH-REDE-LOCAL,
# BROKER-ENERGIA); device/docs so tem API-NURA/TESTE-MANUAL.
# Sem a raiz (instalacao so da subarvore device), avisa e segue.
DOCS_RAIZ=0
if [ -d "$SRC/../../docs" ]; then
    mkdir -p "$DEST/docs"
    cp "$SRC/../../docs/"*.md "$DEST/docs/" 2>/dev/null || true
    DOCS_RAIZ=1
    say "docs da raiz copiadas para $DEST/docs/ (Documentation= das unidades)"
else
    say "AVISO: docs da raiz nao encontradas em $SRC/../../docs; Documentation= de algumas unidades apontara para arquivo ausente"
fi
# Avatar/wallpaper: decodifica o .b64 ja na instalacao; o shell
# prefere o .png e so cai no .b64 se a decodificacao falhar aqui.
python3 -c '
import base64, os, sys
for rel in ("assets/avatar/muse-avatar.png",
            "assets/wallpaper/nurarm-wallpaper.png"):
    png = os.path.join(sys.argv[1], rel)
    if not os.path.isfile(png) and os.path.isfile(png + ".b64"):
        try:
            with open(png + ".b64", "rb") as fh:
                raw = base64.b64decode(fh.read())
            with open(png, "wb") as fh:
                fh.write(raw)
            os.chmod(png, 0o644)
            print("[install-nura] decodificado: " + png)
        except Exception as exc:
            print("[install-nura] AVISO: nao decodifiquei %s (%s); "
                  "shell usa o .b64 em runtime" % (png, exc))
' "$DEST"
mkdir -p "$DEST/assets/splash"
cp "$SRC/assets/splash/"*.png "$DEST/assets/splash/" 2>/dev/null || true
chown -R root:root "$DEST"
chmod 0755 "$DEST/src/"*.py

say "=== 4/5  instalando o servico ==="
ENABLE_FALHOU=0
if [ "$SYSTEMD_PRESENTE" = "1" ]; then
    mkdir -p /etc/systemd/system
    # Unidades em todos os destinos detectados: primeiro o caminho
    # que o systemd desta build enxerga (UnitPath), depois o padrao
    # /etc/systemd/system. Falha num destino registra e segue: nada
    # de instalacao parcial silenciosa (PR #23).
    for dir in $UNIT_DESTINOS; do
        if ! mkdir -p "$dir"; then
            ENABLE_FALHOU=1
            say "AVISO: nao consegui criar $dir; unidades nao instaladas ali, o resto continua"
            continue
        fi
        for unidade in nura-shell.service nura-wake.service nura-boot-splash.service \
                       nura-power-broker.service nura.target; do
            if ! install -o root -g root -m 0644 \
                    "$SRC/packaging/$unidade" "$dir/$unidade"; then
                ENABLE_FALHOU=1
                say "AVISO: nao consegui instalar $unidade em $dir; o resto continua"
            fi
        done
        if [ "$LD36_OK" = "1" ]; then
            for unidade in nura-ld36.service nura-tv-audio.service; do
                if ! install -o root -g root -m 0644 \
                        "$SRC/packaging/$unidade" "$dir/$unidade"; then
                    ENABLE_FALHOU=1
                    say "AVISO: nao consegui instalar $unidade em $dir; o resto continua"
                fi
            done
        fi
        if ! install -o root -g root -m 0644 \
                "$SRC/packaging/nura-ssh-rede.service" \
                "$dir/nura-ssh-rede.service"; then
            ENABLE_FALHOU=1
            say "AVISO: nao consegui instalar nura-ssh-rede.service em $dir; o resto continua"
        fi
        if ! install -o root -g root -m 0644 \
                "$SRC/packaging/nura-game-mode.service" \
                "$dir/nura-game-mode.service"; then
            ENABLE_FALHOU=1
            say "AVISO: nao consegui instalar nura-game-mode.service em $dir; o resto continua"
        fi
    done
    say "systemd: unidades NURA instaladas em $UNIT_DESTINOS"
    # daemon-reload ANTES de qualquer enable/start de unidade recem-
    # copiada. Falha aqui ou no enable NAO aborta a instalacao
    # (17/12/2026: "Unit nura-ld36.service does not exist" matou o
    # script e pulou nura-update, su/PAM e sudoers): registra, segue
    # todas as etapas e reporta no fim com exit != 0.
    systemctl daemon-reload || say "AVISO: systemctl daemon-reload falhou; tentando enable mesmo assim"
    # Unidades de pacote fora do UnitPath (CANDW: bluetooth/bluealsa
    # not-found com pacote instalado, porque o UnitPath so tinha
    # /run/nura/units e as unidades do apk vivem em /usr/lib/...).
    # Copia para todos os destinos onde o boot enxerga; dbus junto
    # porque bluetooth.service o exige. Nao achou em lugar nenhum =
    # pacote sem unidade systemd: falha alto na verificacao.
    COPIOU_UNIDADE_PACOTE=0
    for unidade in bluetooth.service bluealsa.service dbus.service dbus.socket; do
        if systemctl cat "$unidade" >/dev/null 2>&1; then
            continue
        fi
        origem_unidade=""
        for dir_padrao in /usr/lib/systemd/system /lib/systemd/system \
                          /usr/local/lib/systemd/system; do
            if [ -f "$dir_padrao/$unidade" ]; then
                origem_unidade="$dir_padrao/$unidade"
                break
            fi
        done
        if [ -z "$origem_unidade" ]; then
            case "$unidade" in
                bluetooth.service|bluealsa.service)
                    ENABLE_FALHOU=1
                    say "AVISO: $unidade nao encontrada (nem no UnitPath nem nos diretorios padrao); pacote sem unidade systemd? TV + som fica sem daemon" ;;
            esac
            continue
        fi
        for dir in $UNIT_DESTINOS; do
            if install -o root -g root -m 0644 "$origem_unidade" "$dir/$unidade"; then
                COPIOU_UNIDADE_PACOTE=1
            else
                ENABLE_FALHOU=1
                say "AVISO: nao consegui copiar $unidade para $dir; o resto continua"
            fi
        done
        say "systemd: $unidade copiada de $origem_unidade para $UNIT_DESTINOS (fora do UnitPath era not-found)"
    done
    if [ "$COPIOU_UNIDADE_PACOTE" = "1" ]; then
        systemctl daemon-reload || say "AVISO: daemon-reload apos copiar unidades de pacote falhou"
    fi
    for unidade in bluetooth.service bluealsa.service; do
        if systemctl cat "$unidade" >/dev/null 2>&1; then
            if systemctl enable "$unidade" >/dev/null 2>&1; then
                say "systemd: $unidade habilitada"
            else
                ENABLE_FALHOU=1
                say "AVISO: nao consegui habilitar $unidade; TV + som pode ficar sem daemon"
            fi
        fi
    done
    # O desktop NAO e habilitado aqui (passo a parte), mas o servico
    # do espelhamento sim: sem ele o botao nasce morto a cada boot,
    # que era exatamente o problema. Habilitar nao inicia a sessao;
    # espelhar continua exigindo o toque no botao.
    if [ "$LD36_OK" = "1" ]; then
        if systemctl enable nura-ld36.service || \
           systemctl enable "$UNIT_PRIMARIO/nura-ld36.service" || \
           systemctl enable /etc/systemd/system/nura-ld36.service; then
            say "systemd: desktop NAO habilitado; nura-ld36 habilitado (botao persistente)"
        else
            ENABLE_FALHOU=1
            say "AVISO: nao consegui habilitar nura-ld36.service; o resto da instalacao continua e a falha sera reportada no fim"
        fi
        if systemctl enable nura-tv-audio.service || \
           systemctl enable "$UNIT_PRIMARIO/nura-tv-audio.service" || \
           systemctl enable /etc/systemd/system/nura-tv-audio.service; then
            say "systemd: nura-tv-audio habilitado (cartao TV + som)"
        else
            ENABLE_FALHOU=1
            say "AVISO: nao consegui habilitar nura-tv-audio.service; o resto continua"
        fi
    else
        say "systemd: desktop NAO habilitado; nura-ld36/nura-tv-audio NAO instalados (fonte ausente)"
    fi
    # SSH rede local: habilitar a unidade NAO abre porta (o sshd so
    # sobe no toggle do Control Center, como dev, so na wlan0).
    if systemctl enable nura-ssh-rede.service || \
       systemctl enable "$UNIT_PRIMARIO/nura-ssh-rede.service" || \
       systemctl enable /etc/systemd/system/nura-ssh-rede.service; then
        say "systemd: nura-ssh-rede habilitado (toggle SSH rede local; sshd desligado ate o toggle)"
    else
        ENABLE_FALHOU=1
        say "AVISO: nao consegui habilitar nura-ssh-rede.service; o resto continua"
    fi
    if systemctl enable nura-game-mode.service || \
       systemctl enable "$UNIT_PRIMARIO/nura-game-mode.service" || \
       systemctl enable /etc/systemd/system/nura-game-mode.service; then
        say "systemd: nura-game-mode habilitado (toggle Modo jogo; desligado ate o toggle)"
    else
        ENABLE_FALHOU=1
        say "AVISO: nao consegui habilitar nura-game-mode.service; o resto continua"
    fi
    # Links .wants criados pelo instalador, em cada destino do
    # UnitPath real (CANDW: `systemctl enable` com UnitPath so em
    # /run criava enabled-runtime que morria no reboot, e link em
    # /etc fora do UnitPath era invisivel; boot em target proprio
    # nem alcancava multi-user). Quem sobe e o nura.target
    # versionado; o wake segue o shell. Desktop continua NAO
    # habilitado aqui (passo separado).
    HABILITADAS="nura-ssh-rede.service nura-game-mode.service"
    if [ "$LD36_OK" = "1" ]; then
        HABILITADAS="nura-ld36.service nura-tv-audio.service $HABILITADAS"
    fi
    criar_link_wants() {
        # $1 destino, $2 diretorio .wants, $3 unidade
        if mkdir -p "$1/$2" && ln -sf "../$3" "$1/$2/$3"; then
            return 0
        fi
        ENABLE_FALHOU=1
        say "AVISO: nao consegui criar link $1/$2/$3; o resto continua"
        return 1
    }
    for dir in $UNIT_DESTINOS; do
        for unidade in $HABILITADAS; do
            criar_link_wants "$dir" nura.target.wants "$unidade" || true
            criar_link_wants "$dir" multi-user.target.wants "$unidade" || true
        done
        criar_link_wants "$dir" multi-user.target.wants nura.target || true
        criar_link_wants "$dir" nura-shell.service.wants nura-wake.service || true
        case "$BOOT_TARGET" in
            ''|multi-user.target|nura.target) ;;
            *) criar_link_wants "$dir" "$BOOT_TARGET.wants" nura.target || true ;;
        esac
    done
    say "systemd: links .wants criados em $UNIT_DESTINOS (nura.target.wants + multi-user.target.wants; nura-wake em nura-shell.service.wants${BOOT_TARGET:+; nura.target em $BOOT_TARGET.wants})"
    systemctl daemon-reload || say "AVISO: daemon-reload apos links .wants falhou"
else
    install -o root -g root -m 0755 "$SRC/packaging/nura-shell.initd" /etc/init.d/nura-shell
    install -o root -g root -m 0755 "$SRC/packaging/nura-boot-splash.initd" /etc/init.d/nura-boot-splash
    if [ "$LD36_OK" = "1" ]; then
        install -o root -g root -m 0755 "$SRC/packaging/nura-ld36.initd" /etc/init.d/nura-ld36
        install -o root -g root -m 0755 "$SRC/packaging/nura-tv-audio.initd" /etc/init.d/nura-tv-audio
        rc-update add nura-ld36 default 2>/dev/null || true
        rc-update add nura-tv-audio default 2>/dev/null || true
        say "OpenRC: desktop NAO habilitado; nura-ld36 e nura-tv-audio no runlevel default"
    else
        say "OpenRC: desktop NAO habilitado; nura-ld36/nura-tv-audio NAO instalados (fonte ausente)"
    fi
    install -o root -g root -m 0755 "$SRC/packaging/nura-power-broker.initd" /etc/init.d/nura-power-broker
    install -o root -g root -m 0755 "$SRC/packaging/nura-ssh-rede.initd" /etc/init.d/nura-ssh-rede
    rc-update add nura-ssh-rede default 2>/dev/null || true
    say "OpenRC: nura-ssh-rede no runlevel default (sshd desligado ate o toggle)"
    install -o root -g root -m 0755 "$SRC/packaging/nura-game-mode.initd" /etc/init.d/nura-game-mode
    rc-update add nura-game-mode default 2>/dev/null || true
    say "OpenRC: nura-game-mode no runlevel default (desligado ate o toggle)"
fi
# M11: recovery, teste manual e helper de brilho nao sao exclusivos
# do systemd. Antes so o ramo systemd os instalava e o OpenRC ficava
# sem brilho via sudo e sem nura-test (instalado != aparelho).
# Assistente pessoal: CLI + exemplo de config. A chave real NUNCA vem
# do repositorio; fica em ~/.config/nura/assistant.json (0600).
install -o root -g root -m 0755 "$SRC/packaging/nura-assistant" /usr/bin/nura-assistant
install -o root -g root -m 0644 "$SRC/packaging/assistant.json.exemplo" "$CONF/assistant.json.exemplo"
install -o root -g root -m 0644 "$SRC/packaging/tv-audio.conf.exemplo" "$CONF/tv-audio.conf.exemplo"
if [ -f "$CONF/tv-audio.conf" ]; then
    say "TV + som: config real $CONF/tv-audio.conf preservada"
else
    say "TV + som: sem receptor configurado; copie $CONF/tv-audio.conf.exemplo para $CONF/tv-audio.conf e preencha o receptor"
fi
install -o root -g root -m 0755 "$SRC/packaging/nura-recovery" /usr/bin/nura-recovery
install -o root -g root -m 0755 "$SRC/packaging/nura-test" /usr/bin/nura-test
install -o root -g root -m 0755 "$SRC/packaging/nura-brightness" /usr/bin/nura-brightness
install -o root -g root -m 0755 "$SRC/packaging/nura-update" /usr/bin/nura-update
install -o root -g root -m 0755 "$SRC/packaging/nura-verify-update.py" /usr/bin/nura-verify-update
# Assinatura de atualizacao (etapa 2): pina a chave PUBLICA do dono
# somente se ainda nao houver uma. Uma chave ja pinada nunca e
# trocada pelo instalador (troca de chave e ato manual do dono,
# como root); divergencia vira aviso alto, nao substituicao.
if [ -f "$CONF/update-signing.pub" ]; then
    if [ -f "$SRC/packaging/update-signing.pub" ] && \
       ! cmp -s "$SRC/packaging/update-signing.pub" "$CONF/update-signing.pub"; then
        say "AVISO: chave publica do pacote difere da pinada em $CONF/update-signing.pub; mantida a pinada"
    else
        say "assinatura: chave publica ja pinada em $CONF/update-signing.pub (preservada)"
    fi
elif [ -f "$SRC/packaging/update-signing.pub" ]; then
    install -o root -g root -m 0644 "$SRC/packaging/update-signing.pub" "$CONF/update-signing.pub"
    say "assinatura: chave publica pinada em $CONF/update-signing.pub"
else
    say "AVISO: sem packaging/update-signing.pub; nura-update recusara ate a chave publica ser provisionada (ou arquivo de transicao $CONF/allow-unsigned-update criado pelo dono)"
fi
# A2: broker de energia/carga + helpers estreitos (contrato do desktop).
install -o root -g root -m 0644 "$SRC/packaging/power_broker.py" "$DEST/power_broker.py"
install -o root -g root -m 0644 "$SRC/packaging/ssh_rede_service.py" "$DEST/ssh_rede_service.py"
install -o root -g root -m 0644 "$SRC/packaging/game_mode_service.py" "$DEST/game_mode_service.py"
# Teto do cache Chromium/Mesa no overlay (Etapa A GPU): chamado no
# ExecStartPre do nura-shell, como dev, antes do desktop subir.
install -o root -g root -m 0644 "$SRC/packaging/nura-cache-limpeza.py" "$DEST/nura-cache-limpeza.py"
# Log proprio (nura_log): ao lado de cada servico que o importa --
# $DEST (game-mode/ssh-rede), $DEST/ld36 (ld36/tv-audio) e
# $DEST/src (shell/assistente, via cp -r de v9/src).
install -o root -g root -m 0644 "$SRC/v9/src/nura_log.py" "$DEST/nura_log.py"
if [ "$LD36_OK" = "1" ]; then
    install -o root -g root -m 0644 "$SRC/v9/src/nura_log.py" "$DEST/ld36/nura_log.py"
fi
if [ -s /home/dev/.ssh/authorized_keys ]; then
    say "SSH rede local: ~/.ssh/authorized_keys do dev presente (preservado)"
else
    say "SSH rede local: sem chave em /home/dev/.ssh/authorized_keys; toggle fica bloqueado ate uma chave publica ser autorizada (instalador nao cria chave de acesso)"
fi
install -o root -g root -m 0755 "$SRC/packaging/nura-power" /usr/bin/nura-power
install -o root -g root -m 0755 "$SRC/packaging/nura-charge-control" /usr/bin/nura-charge-control
# A4: autenticacao do Xorg (cookie de sessao + wrapper com -auth).
install -o root -g root -m 0644 "$SRC/packaging/nura-xauth.py" "$DEST/nura-xauth.py"
install -o root -g root -m 0755 "$SRC/packaging/nura-boot-splash.py" "$DEST/nura-boot-splash.py"
install -o root -g root -m 0755 "$SRC/packaging/nura-xorg" /usr/bin/nura-xorg
# Glamor+toque: config INERTE em $DEST/xorg/. Nada e copiado para
# diretorio de config automatica do Xorg e nenhuma sessao passa a
# usa-la: habilitar e passo explicito pos-validacao fisica, com
# rollback a mao (travamento/bootloop de 17/12/2026).
mkdir -p "$DEST/xorg"
install -o root -g root -m 0644 "$SRC/packaging/nura-xorg-glamor.conf" "$DEST/xorg/nura-xorg-glamor.conf"
say "glamor+toque: config inerte em $DEST/xorg/nura-xorg-glamor.conf (NAO habilitada)"
if [ -d /etc/sudoers.d ] && command -v sudo >/dev/null 2>&1; then
    if command -v visudo >/dev/null 2>&1; then
        visudo -cf "$SRC/packaging/nura-brightness-sudoers"
        visudo -cf "$SRC/packaging/nura-update-sudoers"
        visudo -cf "$SRC/packaging/nura-power-sudoers"
        install -o root -g root -m 0440 "$SRC/packaging/nura-brightness-sudoers" /etc/sudoers.d/nura-brightness
        install -o root -g root -m 0440 "$SRC/packaging/nura-update-sudoers" /etc/sudoers.d/nura-update
        install -o root -g root -m 0440 "$SRC/packaging/nura-power-sudoers" /etc/sudoers.d/nura-power
        say "sudoers: brilho, nura-update (sem argumentos) e energia/carga (argumentos fixos) liberados para dev (allowlist)"
    else
        say "AVISO: visudo nao encontrado; sudoers de brilho NAO instalado (o helper foi instalado, mas o sudo nao o liberara)"
    fi
else
    say "AVISO: sudo ou /etc/sudoers.d ausente; sudoers de brilho NAO instalado (o helper foi instalado, mas o sudo nao o liberara)"
fi

# Recuperacao local: pam.d/su + setuid do su (causa confirmada no
# Nubia em 2026-12-16; docs/ADMIN-LOCAL.md). Idempotente, com backup
# e log; nao toca senhas/shadow nem da sudo geral.
say "reparando su local (pam.d/su + setuid, backup em ${BACKUP:-$STATE/backup})"
NURA_SU_BACKUP="${BACKUP:-$STATE/backup}" sh "$SRC/packaging/nura-fix-su.sh"

say "=== 5/5  verificando a instalacao ==="
FALHAS=0
for f in "$DEST/src/nura_shell.py" "$DEST/src/nura_terminal.py" \
         /usr/bin/nura-assistant "$DEST/src/nura_assistant.py" \
         /usr/bin/nura-recovery /usr/bin/nura-test \
         /usr/bin/nura-brightness /usr/bin/nura-update /usr/bin/nura-verify-update \
         /usr/bin/nura-power /usr/bin/nura-charge-control \
         "$DEST/power_broker.py" "$DEST/ssh_rede_service.py" "$DEST/game_mode_service.py" \
         "$DEST/nura-cache-limpeza.py" \
         "$DEST/nura_log.py" "$DEST/src/nura_log.py" \
         "$DEST/nura-xauth.py" /usr/bin/nura-xorg \
         "$DEST/xorg/nura-xorg-glamor.conf"; do
    if [ ! -e "$f" ]; then
        say "FALTA: $f"
        FALHAS=1
    fi
done
if [ "$LD36_OK" = "1" ]; then
    for f in "$DEST/ld36/ld36_service.py" "$DEST/ld36/tv_audio_service.py" "$DEST/ld36/audio_reconnect.py" "$DEST/ld36/trial_ep0.py" "$DEST/ld36/auth.py" "$DEST/ld36/receiver_auth.py" "$DEST/ld36/nura_log.py" "$CONF/tv-audio.conf.exemplo"; do
        if [ ! -e "$f" ]; then
            say "FALTA: $f"
            FALHAS=1
        fi
    done
fi
if [ "$DOCS_RAIZ" = "1" ]; then
    for f in "$DEST/docs/API-NURA.md" "$DEST/docs/MODO-JOGO.md" \
             "$DEST/docs/SSH-REDE-LOCAL.md" "$DEST/docs/BROKER-ENERGIA.md"; do
        if [ ! -e "$f" ]; then
            say "FALTA: $f (Documentation= de unidade aponta para ca)"
            FALHAS=1
        fi
    done
fi
if [ -d "$SRC/v9/desktop/wake" ] && [ ! -e "$DEST/desktop/wake/wake.py" ]; then
    say "FALTA: $DEST/desktop/wake/wake.py"
    FALHAS=1
fi
if [ -d /etc/pam.d ] && [ ! -e /etc/pam.d/su ]; then
    say "FALTA: /etc/pam.d/su"
    FALHAS=1
fi
for bin in /bin/su /usr/bin/su; do
    if [ -f "$bin" ] && [ ! -u "$bin" ]; then
        say "FALTA: setuid em $bin"
        FALHAS=1
    fi
done
if [ "$SYSTEMD_PRESENTE" = "1" ]; then
    for dir in $UNIT_DESTINOS; do
        for unidade in nura-shell.service nura-wake.service nura-boot-splash.service \
                       nura-power-broker.service nura.target; do
            if [ ! -e "$dir/$unidade" ]; then
                say "FALTA: $dir/$unidade"
                FALHAS=1
            fi
        done
        if [ "$LD36_OK" = "1" ]; then
            for unidade in nura-ld36.service nura-tv-audio.service; do
                if [ ! -e "$dir/$unidade" ]; then
                    say "FALTA: $dir/$unidade"
                    FALHAS=1
                fi
            done
        fi
        if [ ! -e "$dir/nura-ssh-rede.service" ]; then
            say "FALTA: $dir/nura-ssh-rede.service"
            FALHAS=1
        fi
        if [ ! -e "$dir/nura-game-mode.service" ]; then
            say "FALTA: $dir/nura-game-mode.service"
            FALHAS=1
        fi
    done
fi
if [ "$ENABLE_FALHOU" = "1" ]; then
    say "FALTA: habilitar nura-ld36/nura-tv-audio/nura-ssh-rede/nura-game-mode (destinos: $UNIT_DESTINOS; tente: systemctl daemon-reload && systemctl enable nura-ld36.service nura-tv-audio.service nura-ssh-rede.service nura-game-mode.service)"
    FALHAS=1
fi
# Habilitacao real conferida, nao presumida (CANDW: link em /etc
# fora do UnitPath e enabled-runtime em /run pareciam habilitado e
# nada subia). Link tem que existir em cada destino e o systemd
# tem que responder enabled/enabled-runtime para quem sobe.
if [ "$SYSTEMD_PRESENTE" = "1" ]; then
    HABILITADAS="nura-ssh-rede.service nura-game-mode.service"
    if [ "$LD36_OK" = "1" ]; then
        HABILITADAS="nura-ld36.service nura-tv-audio.service $HABILITADAS"
    fi
    for dir in $UNIT_DESTINOS; do
        for unidade in $HABILITADAS; do
            for wants in nura.target.wants multi-user.target.wants; do
                if [ ! -L "$dir/$wants/$unidade" ]; then
                    say "FALTA: link $dir/$wants/$unidade"
                    FALHAS=1
                fi
            done
        done
        if [ ! -L "$dir/nura-shell.service.wants/nura-wake.service" ]; then
            say "FALTA: link $dir/nura-shell.service.wants/nura-wake.service (wake segue o shell)"
            FALHAS=1
        fi
        case "$BOOT_TARGET" in
            ''|multi-user.target|nura.target) ;;
            *)
                if [ ! -L "$dir/$BOOT_TARGET.wants/nura.target" ]; then
                    say "FALTA: link $dir/$BOOT_TARGET.wants/nura.target (boot nao alcanca multi-user)"
                    FALHAS=1
                fi
                ;;
        esac
    done
    if command -v systemctl >/dev/null 2>&1; then
        for unidade in $HABILITADAS bluetooth.service bluealsa.service; do
            estado=$(systemctl is-enabled "$unidade" 2>/dev/null || true)
            case "$estado" in
                enabled|enabled-runtime) ;;
                *)
                    say "FALTA: $unidade is-enabled=${estado:-not-found} (esperado enabled; destinos: $UNIT_DESTINOS)"
                    FALHAS=1
                    ;;
            esac
        done
    fi
    if [ "$BOOT_PERSISTE" != "1" ]; then
        say "FALTA: habilitacao persistente: UnitPath sem /etc/systemd/system e primario $UNIT_PRIMARIO em tmpfs; os links acima morrem no reboot. Remedio na imagem: UnitPath incluindo /etc/systemd/system, ou popular $UNIT_PRIMARIO com nura.target + links .wants, ou boot direto em nura.target"
        FALHAS=1
    fi
fi
# Binarios/libs que o codigo assume, conferidos na instalacao e nao
# no uso (CANDW: bluetoothd/parec/xset ausentes so apareciam no
# cartao/blank). Falha alto listando cada um com o pacote Alpine;
# Chromium/GStreamer sao da imagem (apk deles nao cabe no overlay),
# mas ausencia aqui e erro de instalacao, nao surpresa no desktop.
conferir_binario() {
    if ! tem_binario "$1"; then
        say "FALTA binario: $1 (pacote Alpine: $2)"
        FALHAS=1
    fi
}
conferir_lib() {
    for dir in /usr/lib /lib /usr/local/lib; do
        [ -e "$dir/$1" ] && return 0
    done
    say "FALTA biblioteca: $1 (pacote Alpine: $2)"
    FALHAS=1
}
conferir_binario bluetoothd bluez
conferir_binario bluetoothctl bluez
conferir_binario bluealsad bluez-alsa
conferir_binario pulseaudio pulseaudio
conferir_binario parec pulseaudio-utils
conferir_binario xset xset
conferir_binario ssh-keygen openssh
conferir_binario rfkill util-linux
conferir_binario iw iw
conferir_binario xinput xinput
conferir_binario scrot scrot
conferir_binario chromium chromium
# ANGLE: as libs moram em /usr/lib/chromium (subpacote
# chromium-angle no Alpine edge), nao no /usr/lib do sistema --
# conferir_lib acharia a Mesa do sistema e aprovaria sem ANGLE.
for lib_angle in libEGL.so libGLESv2.so; do
    if [ ! -e "/usr/lib/chromium/$lib_angle" ]; then
        say "FALTA biblioteca ANGLE: /usr/lib/chromium/$lib_angle (pacote Alpine: chromium-angle)"
        FALHAS=1
    fi
done
# Cache Mesa gravavel pelo dev de verdade (nao so existir): testa
# como dev, que e quem roda o Chromium. HOME ausente/symlink ja
# avisou na criacao; aqui so falha se o HOME existe e o cache nao
# esta utilizavel.
if [ -d /home/dev ] && [ ! -L /home/dev ]; then
    if [ -L /home/dev/.cache ] || [ -L "$MESA_CACHE" ] || \
       [ ! -d "$MESA_CACHE" ]; then
        say "FALTA: cache Mesa utilizavel em $MESA_CACHE (diretorio real dev:dev 0700, sem symlink)"
        FALHAS=1
    elif command -v runuser >/dev/null 2>&1; then
        if ! runuser -u dev -- test -w "$MESA_CACHE" 2>/dev/null; then
            say "FALTA: cache Mesa gravavel pelo dev em $MESA_CACHE"
            FALHAS=1
        fi
    elif command -v su >/dev/null 2>&1; then
        if ! su dev -s /bin/sh -c "test -w '$MESA_CACHE'" 2>/dev/null; then
            say "FALTA: cache Mesa gravavel pelo dev em $MESA_CACHE"
            FALHAS=1
        fi
    else
        say "AVISO: sem runuser/su; escrita do dev no cache Mesa nao conferida"
    fi
fi
conferir_lib libX11.so.6 libx11
conferir_lib libXext.so.6 libxext
conferir_lib libasound.so.2 alsa-lib
conferir_lib libgstreamer-1.0.so.0 gstreamer
conferir_lib libgstapp-1.0.so.0 gst-plugins-base
if [ ! -e /usr/lib/gstreamer-1.0/libgstopenh264.so ] && \
   [ ! -e /usr/libexec/gstreamer-1.0/libgstopenh264.so ]; then
    say "FALTA plugin GStreamer: openh264enc (libgstopenh264.so; captura LD36 nao encoda sem ele)"
    FALHAS=1
fi
if [ "$FALHAS" != "0" ]; then
    say "ERRO: instalacao incompleta (itens acima); o restante foi instalado e verificado"
    exit 1
fi
# Importar o codigo recem-copiado como root executaria codigo da
# origem com privilegio total: a verificacao roda como dev, que e
# quem vai executar o desktop.
CODIGO='import os, sys; sys.path.insert(0, os.path.join(os.environ["NURA_DEST"], "src")); import cairo; print("    pycairo", cairo.version); import nura_theme, nura_ui, nura_fb, nura_input; print("    modulos NURA: OK")'
if command -v runuser >/dev/null 2>&1; then
    runuser -u dev -- env HOME="$STATE" NURA_DEST="$DEST" /usr/bin/python3 -B -c "$CODIGO"
elif command -v su >/dev/null 2>&1; then
    su dev -s /bin/sh -c "HOME='$STATE' NURA_DEST='$DEST' /usr/bin/python3 -B -c '$CODIGO'"
else
    say "AVISO: sem runuser/su; verificacao de importacao pulada (nao importar como root)"
fi

say ""
say "INSTALADO. O desktop NAO foi habilitado no boot."
say "para iniciar manualmente:  python3 $DEST/src/nura_shell.py"
say "para habilitar no boot (passo autorizado a parte):"
say "    systemctl enable nura-shell.service"
say "glamor+toque NAO habilitado: config inerte em $DEST/xorg/nura-xorg-glamor.conf"
say "TV + som: servico nura-tv-audio habilitado; som so com receptor em $CONF/tv-audio.conf e pacotes instalados"
say "SSH rede local: servico nura-ssh-rede habilitado; sshd DESLIGADO ate o toggle no Control Center (dev, so IP da wlan0, porta 2222, so chave)"
say "Modo jogo: servico nura-game-mode habilitado; DESLIGADO ate o toggle no Control Center (trava termica 55/60 C, bateria 30%)"
say "quem sobe no boot: nura.target (links .wants conferidos em $UNIT_DESTINOS${BOOT_TARGET:+, boot em $BOOT_TARGET}); nura-wake segue o nura-shell"
if [ "$SSH_REDE_PKG_OK" != "1" ]; then
    say "AVISO: sshd ausente; instale openssh antes de usar o toggle SSH rede local"
fi
if [ "$VOZ_PKG_OK" != "1" ]; then
    say "AVISO: pacotes de voz ausentes; instale alsa-utils espeak-ng e confira com nura-assistant --voz-diagnostico"
fi
if [ "$TV_AUDIO_PKG_OK" != "1" ]; then
    say "AVISO: pacotes TV + som ausentes; instale pulseaudio pulseaudio-utils bluez bluez-alsa alsa-utils antes de testar o som"
fi
if [ "$FERRAMENTAS_PKG_OK" != "1" ]; then
    say "AVISO: xset/rfkill/iw/xinput/scrot ausentes; instale xset util-linux iw xinput scrot (sem xset o blank nao fica sob controle NurArm; sem xinput o toque nao reata pos-wake)"
fi
say "cache Chromium/Mesa com teto de 64 MiB no overlay (poda no ExecStartPre do nura-shell; log /run/nura/cache.log); ANGLE conferido em /usr/lib/chromium (chromium-angle) e cache Mesa dev:dev 0700"
say "sessao de teste explicita (com rollback a mao): nura-xorg :0 -config $DEST/xorg/nura-xorg-glamor.conf"
if [ "$GLAMOR_DRIVER_OK" != "1" ]; then
    say "AVISO: drivers evdev/modesetting ausentes; instale xf86-input-evdev e xf86-video-modesetting antes de qualquer teste glamor"
fi
say "log desta instalacao: $LOG"

# CI: revalidacao apos merge da dev (PR #17)

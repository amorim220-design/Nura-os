#!/usr/bin/env python3
"""Regressao M8/M10-M13 da auditoria estatica de 16/12/2026.

M8  terminal: filtro contornavel (aspas, sh -c, python3 -c, variavel),
    chmod fora da lista, rm -rf em diretorio de sistema, historico
    sem 0600/0700, ambiente herdado com variaveis de injecao.
M10 instalador: argumento desconhecido caia na instalacao real,
    --dry-run exigia root, log prometido nunca era escrito.
M11 empacotamento: helper de brilho/sudoers e nura-test so no ramo
    systemd (instalado != aparelho no OpenRC).
M12 nura-recovery sem python3 -I: cwd sombreava a stdlib; systemctl
    chamado pelo nome (PATH).
M13 VM exportava o disco pos-primeira-boot com machine-id e chaves
    SSH de host identicos para todos.

Sem aparelho e sem pytest:  python3 test_med_pack.py
O instalador so e executado com --dry-run/--help/argumento invalido e
com PATH minimo (sem apk), para nunca disparar instalacao real.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(HERE, "..")
SRC = os.path.join(BASE, "v9", "src")
PKG = os.path.join(BASE, "packaging")
VM = os.path.join(BASE, "vm")
sys.path.insert(0, SRC)

import nura_terminal  # noqa: E402
import nura_recovery  # noqa: E402
from nura_terminal import TerminalApp, is_blocked, blocked_reason  # noqa: E402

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


# ----------------------------------------------------------------------
# M8 — filtro do terminal
# ----------------------------------------------------------------------

def test_m8_filtro():
    print("\n=== M8: filtro nao contornavel pelas vias obvias ===")
    bloqueados = [
        "chmod 777 /etc/shadow",
        "chmod +s /tmp/x",
        "s''udo ls",
        's"u"do ls',
        "\\sudo ls",
        "sh -c 'sudo ls'",
        "bash -c \"mount /dev/sda /mnt\"",
        "python3 -c 'import os; os.system(\"id\")'",
        "perl -e 'system(\"id\")'",
        "x=sudo; $x ls",
        "sudo${IFS}ls",
        "rm -rf /usr",
        "rm -rf /etc/*",
        "rm -rf --no-preserve-root /",
        "eval sudo ls",
    ]
    for cmd in bloqueados:
        check("bloqueado: %r" % cmd, is_blocked(cmd) is True,
              "motivo=%r" % blocked_reason(cmd))
    livres = [
        "ls -la",
        "echo ola",
        "rm -rf ./build",
        "rm arquivo.txt",
        "python3 script.py",
        "sh script.sh",
        "cat /etc/hostname",
        "echo \"ola mundo\"",
    ]
    for cmd in livres:
        check("livre: %r" % cmd, is_blocked(cmd) is False,
              "motivo=%r" % blocked_reason(cmd))
    check("filtro documentado como anti-acidente, nao fronteira",
          "anti-acidente" in ler(SRC, "nura_terminal.py"))


def test_m8_historico_e_env():
    print("\n=== M8: historico 0600/0700 e ambiente saneado ===")
    tmp = tempfile.mkdtemp(prefix="nura-med-")
    try:
        hist = os.path.join(tmp, "nura", "history")
        app = TerminalApp(shell=None, history_path=hist)
        app.history = ["echo oi"]
        check("save_history ok", app.save_history() is True)
        modo_f = stat.S_IMODE(os.stat(hist).st_mode)
        modo_d = stat.S_IMODE(os.stat(os.path.dirname(hist)).st_mode)
        check("historico 0600", modo_f == 0o600, oct(modo_f))
        check("diretorio do historico 0700", modo_d == 0o700, oct(modo_d))
        os.chmod(hist, 0o644)
        app.save_history()
        modo_f = stat.S_IMODE(os.stat(hist).st_mode)
        check("historico pre-existente 0644 volta a 0600",
              modo_f == 0o600, oct(modo_f))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    sanitizar = getattr(nura_terminal, "_sanitize_env", None)
    check("existe saneamento de ambiente", callable(sanitizar))
    if callable(sanitizar):
        env = sanitizar({"PATH": "/usr/bin", "HOME": "/home/dev",
                         "LD_PRELOAD": "/tmp/x.so", "PYTHONPATH": "/tmp",
                         "IFS": "x", "ENV": "/tmp/rc", "BASH_ENV": "/tmp/rc",
                         "NODE_OPTIONS": "--require /tmp/x"})
        check("mantem PATH/HOME",
              env.get("PATH") == "/usr/bin" and env.get("HOME") == "/home/dev")
        for var in ("LD_PRELOAD", "PYTHONPATH", "IFS", "ENV", "BASH_ENV",
                    "NODE_OPTIONS"):
            check("remove %s do ambiente da sessao" % var, var not in env)


# ----------------------------------------------------------------------
# M10/M11 — instalador
# ----------------------------------------------------------------------

def _rodar_instalador(args):
    """Roda o instalador com PATH minimo: sem apk, nada instala."""
    tmp = tempfile.mkdtemp(prefix="nura-med-path-")
    try:
        for ferramenta in ("id", "dirname"):
            alvo = shutil.which(ferramenta)
            if alvo:
                os.symlink(alvo, os.path.join(tmp, ferramenta))
        env = {"PATH": tmp, "HOME": tmp}
        return subprocess.run(
            ["/bin/sh", os.path.join(PKG, "install-nura.sh")] + args,
            capture_output=True, text=True, env=env, timeout=30)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_m10_instalador():
    print("\n=== M10: argumentos, dry-run sem root, log ===")
    r = _rodar_instalador(["--dryrun"])          # erro de digitacao
    saida = r.stdout + r.stderr
    check("argumento desconhecido aborta com uso (exit 2)",
          r.returncode == 2 and "uso:" in saida.lower(),
          "rc=%d saida=%r" % (r.returncode, saida[:200]))
    r = _rodar_instalador(["--dry-run", "extra"])
    check("argumento extra aborta com uso (exit 2)",
          r.returncode == 2, "rc=%d" % r.returncode)
    r = _rodar_instalador(["--help"])
    check("--help mostra uso e sai 0",
          r.returncode == 0 and "uso:" in (r.stdout + r.stderr).lower(),
          "rc=%d" % r.returncode)

    log = "/var/log/nura-install.log"
    antes = os.stat(log).st_mtime if os.path.exists(log) else None
    r = _rodar_instalador(["--dry-run"])
    depois = os.stat(log).st_mtime if os.path.exists(log) else None
    check("--dry-run sai 0 sem exigir root/apk", r.returncode == 0,
          "rc=%d saida=%r" % (r.returncode, (r.stdout + r.stderr)[:200]))
    check("--dry-run nao escreve o log", antes == depois)
    check("--dry-run anuncia que nada foi alterado",
          "dry-run" in r.stdout and "nenhuma" in r.stdout)

    s = ler(PKG, "install-nura.sh")
    check("log e de fato escrito (append em $LOG)", '>> "$LOG"' in s)
    check("root so e exigido fora do dry-run",
          s.index('"$DRY" = "1"') < s.index("precisa de root")
          or "precisa de root" in s.split("dry-run: nenhuma")[1])
    check("backup antes de sobrescrever instalacao anterior",
          "backup" in s and "cp -a" in s)
    check("origem conferida antes de instalar (arquivos esperados)",
          "nura_shell.py" in s and "ERRO: origem incompleta" in s)
    check("verificacao pos-instalacao nao importa codigo como root",
          "runuser" in s or "su dev" in s)


def test_m11_empacotamento():
    print("\n=== M11: helper/sudoers/nura-test nos dois inits ===")
    s = ler(PKG, "install-nura.sh")
    # As instalacoes em /usr/bin precisam estar FORA do if systemd/OpenRC:
    # depois do fechamento (fi) do bloco que escolhe o servico.
    trecho = s[s.index("instalando o servico"):]
    depois_do_if = trecho[trecho.index("\nfi\n"):]
    for nome in ("nura-recovery", "nura-test", "nura-brightness"):
        check("%s instalado fora do ramo systemd" % nome,
              nome in depois_do_if)
    check("sudoers instalado com validacao visudo quando presente",
          "visudo -cf" in depois_do_if
          and "/etc/sudoers.d/nura-brightness" in depois_do_if)
    check("aviso explicito se sudoers nao puder ser instalado",
          "sudoers" in depois_do_if and "AVISO" in depois_do_if)
    check("verificacao pos-instalacao confere os arquivos instalados",
          "verificando a instalacao" in s and "FALTA" in s)

    t = ler(PKG, "nura-test")
    check("nura-test nao depende de systemd-run sem systemd",
          "[ -d /run/systemd/system ]" in t)
    check("nura-test so chama systemctl com systemd presente",
          "command -v /usr/bin/systemctl" in t
          or "[ -d /run/systemd/system ]" in t.split("systemctl")[0])


# ----------------------------------------------------------------------
# M12 — nura-recovery isolado
# ----------------------------------------------------------------------

def test_m12_recovery():
    print("\n=== M12: python3 -IB e systemctl absoluto ===")
    w = ler(PKG, "nura-recovery")
    check("wrapper usa python3 -IB", "python3 -IB" in w)
    initd = ler(PKG, "nura-shell.initd")
    check("initd importa recovery com -IB (roda como root)",
          initd.count("python3 -IB") >= 2, repr(initd.count("python3 -IB")))

    # Comportamento: json.py plantado no cwd nao sombreia a stdlib.
    tmp = tempfile.mkdtemp(prefix="nura-med-cwd-")
    try:
        with open(os.path.join(tmp, "json.py"), "w") as f:
            f.write("raise RuntimeError('sombra')\n")
        codigo = ("import sys; sys.path.insert(0, %r); "
                  "import nura_recovery; print(nura_recovery.SYSTEMD_UNIT)"
                  % SRC)
        r = subprocess.run([sys.executable, "-IB", "-c", codigo],
                           capture_output=True, text=True, cwd=tmp,
                           timeout=30)
        check("cwd com json.py nao sombreia stdlib (-IB)",
              r.returncode == 0 and "nura-shell.service" in r.stdout,
              "rc=%d err=%r" % (r.returncode, r.stderr[:200]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    chamadas = []
    original = nura_recovery.subprocess.call
    nura_recovery.subprocess.call = lambda args, **kw: chamadas.append(args) or 0
    try:
        nura_recovery._systemctl("is-enabled", "nura-shell.service")
    finally:
        nura_recovery.subprocess.call = original
    check("systemctl chamado por caminho absoluto",
          bool(chamadas) and os.path.isabs(chamadas[0][0]),
          repr(chamadas))


# ----------------------------------------------------------------------
# M13 — VM sem identidade da primeira boot
# ----------------------------------------------------------------------

def test_m13_vm():
    print("\n=== M13: exportacao sem identidade da 1a boot ===")
    s = ler(VM, "build-qemu.sh")
    check("cloud-init clean antes de exportar", "cloud-init clean" in s)
    check("remove chaves SSH de host", "ssh_host_" in s and "rm -f" in s)
    check("trunca machine-id", ": > /etc/machine-id" in s)
    check("limpeza condicionada a marcador (so na build)",
          "ConditionPathExists=/var/lib/nura-vm/export-clean-pending" in s)
    check("cloud-init nao reroda no boot do usuario",
          "cloud-init.disabled" in s)
    check("identidade regenerada no boot do usuario (ssh-keygen -A)",
          "ssh-keygen -A" in s)
    check("build espera a limpeza antes de converter o disco",
          0 < s.index("\nwait_for_cleaned\n") < s.index("qemu-img convert"))
    check("logs/journal limpos", "/var/log/journal" in s)


def test_instalador_robustez():
    print("\n=== instalador: espaco, apk sem cache, enable nao fatal ===")
    s = ler(PKG, "install-nura.sh")
    # Espaco conferido antes de apk/copia (overlay RAM 256 MB encheu).
    check("conferencia de espaco antes do apk",
          0 < s.index("conferir_espaco") < s.index("apk add --no-cache"))
    check("aborto limpo por espaco, sem alterar nada",
          "espaco livre insuficiente" in s and "Nada foi alterado" in s)
    check("apk sem cache (nao enche o overlay)",
          "apk add --no-cache python3 py3-cairo" in s
          and "apk add python3" not in s)
    check("apk pulado se python3+cairo ja presentes",
          "ja presentes; apk pulado" in s)
    # daemon-reload antes do enable; enable falhando nao aborta o
    # resto (nura-update/su/sudoers nao podem ser pulados).
    check("daemon-reload antes do enable",
          s.index("systemctl daemon-reload")
          < s.index("systemctl enable nura-ld36.service"))
    check("enable com fallback por caminho completo",
          "systemctl enable /etc/systemd/system/nura-ld36.service" in s)
    trecho = s[s.index("systemctl enable nura-ld36.service"):]
    check("falha de enable registrada, nao fatal (set -e nao mata)",
          "ENABLE_FALHOU=1" in trecho.split("else")[0] + trecho[:600]
          or "ENABLE_FALHOU=1" in trecho[:800])
    depois_enable = s[s.index("systemctl enable nura-ld36.service"):]
    check("etapas posteriores vem depois do enable",
          "nura-update\" /usr/bin/nura-update" in depois_enable
          and depois_enable.index("nura-update\" /usr/bin/nura-update")
          < depois_enable.index("nura-fix-su.sh"))
    check("falha de enable reportada na verificacao final",
          "FALTA: habilitar nura-ld36/nura-tv-audio/nura-ssh-rede" in s)
    check("diretorio de unidades garantido",
          "mkdir -p /etc/systemd/system" in s)
    # Funcional: espaco simulado insuficiente aborta limpo no dry-run.
    env = dict(os.environ, NURA_INSTALL_FREE_KB="1024")
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("espaco insuficiente aborta com mensagem clara",
          r.returncode == 1 and "espaco livre insuficiente" in r.stdout,
          "rc=%d saida=%r" % (r.returncode, r.stdout[:200]))
    env = dict(os.environ, NURA_INSTALL_FREE_KB="999999999")
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("espaco suficiente segue o dry-run",
          r.returncode == 0 and "espaco livre OK" in r.stdout,
          "rc=%d" % r.returncode)
    # UnitPath customizado (Nubia 17/12/2026: so /run/nura/units;
    # unidade em /etc/systemd/system nunca era encontrada).
    check("instalador detecta o UnitPath real",
          "systemctl show -p UnitPath" in s
          and "detectar_unitpath" in s)
    check("unidades vao para todos os destinos detectados",
          "for dir in $UNIT_DESTINOS" in s
          and "nura-shell.service nura-wake.service" in s
          and "nura-power-broker.service" in s
          and "nura-ld36.service nura-tv-audio.service" in s
          and '"$dir/$unidade"' in s)
    check("enable tenta o caminho primario detectado",
          'systemctl enable "$UNIT_PRIMARIO/nura-ld36.service"' in s)
    check("verificacao final confere unidade por destino",
          'FALTA: $dir/$unidade' in s
          and "nura-ld36.service nura-tv-audio.service" in s)
    env = dict(os.environ, NURA_INSTALL_FREE_KB="999999999",
               NURA_INSTALL_UNITPATH="/run/nura/units")
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("dry-run mostra destino customizado + padrao",
          r.returncode == 0
          and "UnitPath customizado detectado: /run/nura/units" in r.stdout
          and "/run/nura/units /etc/systemd/system" in r.stdout
          and "nura-ld36.service em /run/nura/units" in r.stdout,
          "rc=%d saida=%r" % (r.returncode, r.stdout[:300]))
    env = dict(os.environ, NURA_INSTALL_FREE_KB="999999999",
               NURA_INSTALL_UNITPATH=(
                   "/etc/systemd/system /run/systemd/system "
                   "/usr/lib/systemd/system"))
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("UnitPath padrao mantem so /etc/systemd/system",
          r.returncode == 0
          and "destino padrao /etc/systemd/system" in r.stdout
          and "customizado" not in r.stdout,
          "rc=%d saida=%r" % (r.returncode, r.stdout[:300]))


    check("TV + som pacotes bluez-alsa (nao bluealsa)",
          "bluez-alsa" in s and "pulseaudio" in s)
    check("TV + som pulseaudio-utils p/ parec (CANDV)",
          "pulseaudio pulseaudio-utils" in s)
    check("TV + som unidade systemd habilitada",
          "systemctl enable nura-tv-audio.service" in s)
    check("TV + som OpenRC no default",
          "rc-update add nura-tv-audio default" in s)
    check("TV + som config real nunca sobrescrita",
          "tv-audio.conf preservada" in s
          and "tv-audio.conf.exemplo" in s)
    for nome in ("nura-tv-audio.service", "nura-tv-audio.initd",
                 "tv-audio.conf.exemplo"):
        check("packaging tem " + nome,
              os.path.isfile(os.path.join(PKG, nome)))

def test_candw_habilitacao_e_binarios():
    print("\n=== CANDW: nura.target, links onde o boot enxerga, binarios ===")
    s = ler(PKG, "install-nura.sh")
    # Quem sobe versionado + links criados pelo instalador em cada
    # destino do UnitPath real (nao so systemctl enable/runtime).
    check("packaging tem nura.target versionado",
          os.path.isfile(os.path.join(PKG, "nura.target")))
    alvo = ler(PKG, "nura.target")
    for unidade in ("nura-ld36.service", "nura-tv-audio.service",
                    "nura-ssh-rede.service", "nura-game-mode.service"):
        check("nura.target quer %s" % unidade, unidade in alvo)
    check("nura.target nao habilita o desktop (passo separado)",
          "Wants=nura-shell" not in alvo)
    check("instalador instala nura.target nos destinos",
          "nura.target" in s and "nura.target.wants" in s)
    check("links .wants em cada destino do UnitPath",
          'criar_link_wants "$dir" nura.target.wants' in s
          and 'criar_link_wants "$dir" multi-user.target.wants' in s)
    check("wake segue o shell (link em nura-shell.service.wants)",
          'criar_link_wants "$dir" nura-shell.service.wants '
          'nura-wake.service' in s)
    check("target de boot detectado (PID1 --unit / get-default)",
          "detectar_boot_target" in s and "--unit=" in s
          and "systemctl get-default" in s)
    check("nura.target ligado nos .wants do target de boot",
          '"$BOOT_TARGET.wants" nura.target' in s)
    check("verificacao confere link e is-enabled, falhando alto",
          "is-enabled=" in s and "FALTA: link" in s)
    check("sem /etc no UnitPath a persistencia falha alto",
          "BOOT_PERSISTE" in s and "habilitacao persistente" in s)
    # Bluetooth: unidade de pacote fora do UnitPath e copiada.
    check("bluetooth/bluealsa copiados para onde o boot enxerga",
          "bluetooth.service bluealsa.service dbus.service" in s
          and "/usr/lib/systemd/system" in s)
    check("conferencia de pacotes TV+som inclui bluetoothd",
          "tem_binario bluetoothd" in s)
    check("dev nos grupos bluetooth/netdev se existirem (rfkill)",
          "for g in bluetooth netdev" in s)
    # Binarios/libs assumidos conferidos na instalacao, com pacote.
    for trecho in ("conferir_binario bluetoothd bluez",
                   "conferir_binario parec pulseaudio-utils",
                   "conferir_binario xset xset",
                   "conferir_binario ssh-keygen openssh",
                   "conferir_binario rfkill util-linux",
                   "conferir_binario iw iw",
                   "conferir_binario chromium chromium",
                   "FALTA biblioteca ANGLE",
                   "chromium-angle",
                   "mesa_shader_cache",
                   "conferir_lib libX11.so.6 libx11",
                   "conferir_lib libgstreamer-1.0.so.0 gstreamer",
                   "libgstopenh264.so"):
        check("verificacao assume: %s" % trecho, trecho in s)
    check("apk das ferramentas pequenas xset/rfkill/iw",
          "apk_instala_lista xset util-linux iw" in s)
    check("ssh confere ssh-keygen, nao so sshd",
          "tem_binario ssh-keygen" in s)
    # Funcional (dry-run): cenario CANDW completo.
    env = dict(os.environ, NURA_INSTALL_FREE_KB="999999999",
               NURA_INSTALL_UNITPATH="/run/nura/units",
               NURA_INSTALL_BOOT_TARGET="nura-wifi-test.target")
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("dry-run CANDW sai 0 e mostra o plano real",
          r.returncode == 0
          and "target de boot detectado: nura-wifi-test.target" in r.stdout
          and "nura-wifi-test.target.wants" in r.stdout
          and "nura.target.wants" in r.stdout
          and "NAO persistem entre boots" in r.stdout
          and "bluetooth.service/bluealsa.service" in r.stdout,
          "rc=%d saida=%r" % (r.returncode, r.stdout[:300]))
    # Boot target invalido nao vira caminho.
    env = dict(os.environ, NURA_INSTALL_FREE_KB="999999999",
               NURA_INSTALL_BOOT_TARGET="../etc/passwd")
    r = subprocess.run(
        ["/bin/sh", os.path.join(PKG, "install-nura.sh"), "--dry-run"],
        capture_output=True, text=True, env=env, timeout=30)
    check("boot target invalido e descartado",
          r.returncode == 0 and "../etc/passwd" not in r.stdout)


def test_sintaxe_shell():
    print("\n=== sintaxe dos scripts shell alterados ===")
    for nome, caminho in [
            ("install-nura.sh", os.path.join(PKG, "install-nura.sh")),
            ("nura-recovery", os.path.join(PKG, "nura-recovery")),
            ("nura-test", os.path.join(PKG, "nura-test")),
            ("build-qemu.sh", os.path.join(VM, "build-qemu.sh"))]:
        shell = "/bin/bash" if nome.endswith("qemu.sh") else "/bin/sh"
        r = subprocess.run([shell, "-n", caminho],
                           capture_output=True, text=True, timeout=30)
        check("%s: %s -n ok" % (nome, shell), r.returncode == 0,
              r.stderr[:200])


if __name__ == "__main__":
    print("NurArm OS — regressao M8/M10-M13 (terminal/packaging/VM)")
    test_m8_filtro()
    test_m8_historico_e_env()
    test_m10_instalador()
    test_m11_empacotamento()
    test_m12_recovery()
    test_m13_vm()
    test_instalador_robustez()
    test_candw_habilitacao_e_binarios()
    test_sintaxe_shell()
    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS (%d): %s" % (len(falhas), falhas)))
    sys.exit(1 if falhas else 0)

#!/usr/bin/env python3
"""SSH rede local: servico (dev, so wlan0), toggle e instalador.

Sem aparelho e sem sshd real: filho e comandos sao fakes injetados;
o que se prova e a maquina de estados, a config gerada (so IP local,
so chave, so dev, sem PAM/root), o protocolo do socket e o cartao
do Control Center com estado real. Validacao fisica (sshd de verdade
na wlan0 do Nubia) continua pendente no aparelho.
"""
import os
import socket
import sys
import tempfile
import threading

try:
    import cairo  # noqa: F401
except ImportError:
    import types
    sys.modules["cairo"] = types.ModuleType("cairo")

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.normpath(os.path.join(HERE, "..", "packaging"))
sys.path.insert(0, PKG)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "v9", "src")))

import ssh_rede_service as svc                       # noqa: E402
import nura_controlcenter as cc                      # noqa: E402

falhas = []


def check(nome, cond, detalhe=""):
    print(("[ OK ] " if cond else "[FALHA] ") + nome
          + ("" if cond else " " + str(detalhe)))
    if not cond:
        falhas.append(nome)


class FakeProc:
    def __init__(self):
        self.alive = True
        self.terminated = False

    def poll(self):
        return None if self.alive else 1

    def terminate(self):
        self.terminated = True
        self.alive = False

    def kill(self):
        self.alive = False

    def wait(self, timeout=None):
        self.alive = False
        return 0


def make_service(td, ip="192.168.1.139", sshd="/bin/true", keys=True):
    keys_path = os.path.join(td, "authorized_keys")
    if keys:
        with open(keys_path, "w") as f:
            f.write("ssh-ed25519 AAAAfake dev@nurarm\n")
        os.chmod(keys_path, 0o600)
    spawned = []
    state = {"ip": ip}

    def spawn(argv):
        spawned.append(list(argv))
        return FakeProc()

    def run(argv):
        if "-f" in argv and "ssh-keygen" in argv[0]:
            with open(argv[argv.index("-f") + 1], "w") as f:
                f.write("fake-host-key\n")
        return 0, ""

    service = svc.SshRede(
        discover=lambda: state["ip"], spawn=spawn, run=run,
        sshd=sshd, state_dir=os.path.join(td, "state"),
        keys_path=keys_path, allowed_owners={os.geteuid(), 0})
    return service, spawned, state


# --- IP local: so RFC1918 -------------------------------------------
for ip, esperado in (("192.168.1.139", True), ("10.0.0.5", True),
                     ("172.16.42.1", True), ("8.8.8.8", False),
                     ("127.0.0.1", False), ("169.254.1.1", False),
                     ("0.0.0.0", False), ("lixo", False), (None, False)):
    check("is_local_ipv4 %r = %s" % (ip, esperado),
          svc.is_local_ipv4(ip) is esperado)
check("discover iface inexistente = None",
      svc.discover_ipv4("nura-inexistente0") is None)

# --- config gerada: fechada -----------------------------------------
cfg = svc.sshd_config("192.168.1.139", 2222, "/var/lib/nura/ssh-rede",
                      "dev", "/home/dev/.ssh/authorized_keys")
for trecho in ("Port 2222", "ListenAddress 192.168.1.139",
               "PasswordAuthentication no", "UsePAM no",
               "PermitRootLogin no", "AllowUsers dev",
               "AuthenticationMethods publickey",
               "AllowTcpForwarding no"):
    check("config tem " + trecho, trecho in cfg)
check("config nunca escuta em tudo", "0.0.0.0" not in cfg)

with tempfile.TemporaryDirectory() as td:
    # nasce desligado; start liga so no IP da wlan0
    service, spawned, state = make_service(td)
    check("nasce idle (sshd desligado)", service.request("status") == "idle")
    check("start = live com endereco real",
          service.request("start") == "live 192.168.1.139:2222")
    check("sshd filho com config propria, foreground",
          spawned and spawned[-1][1:3] == ["-D", "-e"], spawned)
    check("start de novo e idempotente (sem respawn)",
          service.request("start") == "live 192.168.1.139:2222"
          and len(spawned) == 1)
    with open(os.path.join(td, "state", "sshd_config")) as f:
        gerada = f.read()
    check("config em disco escuta so no IP descoberto",
          "ListenAddress 192.168.1.139" in gerada
          and "0.0.0.0" not in gerada)
    check("chave de host persistente gerada no state",
          os.path.isfile(os.path.join(
              td, "state", "ssh_host_ed25519_key")))

    # IP muda: reancora; IP some: blocked e filho parado
    state["ip"] = "192.168.1.200"
    check("IP trocou = reancora no novo",
          service.request("status") == "live 192.168.1.200:2222"
          and len(spawned) == 2)
    state["ip"] = None
    check("IP sumiu = blocked sem-ip-wlan0",
          service.request("status") == "blocked sem-ip-wlan0")
    check("stop volta a idle", service.request("stop") == "idle")

    # filho morre sozinho: error, nunca live inventado
    state["ip"] = "192.168.1.139"
    service.request("start")
    service._proc.alive = False
    check("filho morto = error", service.request("status") == "error")

    # bloqueios honestos
    s2, _, _ = make_service(td, ip=None)
    check("sem IP = blocked sem-ip-wlan0",
          s2.request("start") == "blocked sem-ip-wlan0")
    s3, _, _ = make_service(td, ip="8.8.8.8")
    check("IP publico = blocked ip-nao-local",
          s3.request("start") == "blocked ip-nao-local")
    s4, _, _ = make_service(td, sshd="/nao/existe/sshd")
    check("sem sshd = blocked sem-sshd",
          s4.request("start") == "blocked sem-sshd")
    os.makedirs(os.path.join(td, "sem-chave"))
    s5, _, _ = make_service(os.path.join(td, "sem-chave"), keys=False)
    check("sem chave = blocked sem-chave-autorizada",
          s5.request("start") == "blocked sem-chave-autorizada")
    # CANDW: status unico -- sem chave e blocked desde o nascimento,
    # nao idle na coleta e blocked no cartao
    check("sem chave: status ja e blocked (sem start)",
          s5.request("status") == "blocked sem-chave-autorizada")
    check("sem chave: stop diz o mesmo que o status",
          s5.request("stop") == "blocked sem-chave-autorizada")

    # authorized_keys gravavel por outros nao serve
    solto = os.path.join(td, "keys-soltas")
    with open(solto, "w") as f:
        f.write("ssh-ed25519 AAAAfake\n")
    os.chmod(solto, 0o666)
    check("authorized_keys 0666 recusado",
          not svc.authorized_keys_ok(solto, {os.geteuid()}))
    check("authorized_keys 0600 do dono aceito",
          svc.authorized_keys_ok(os.path.join(td, "authorized_keys"),
                                 {os.geteuid()}))

    # socket real do servico: peercred + comandos fixos
    sock_path = os.path.join(td, "toggle")
    service2, _, _ = make_service(td)
    threading.Thread(target=svc.serve,
                     args=(sock_path, service2, {os.geteuid()}),
                     daemon=True).start()
    for _ in range(100):
        if os.path.exists(sock_path):
            break
        threading.Event().wait(0.01)
    check("socket do toggle existe", os.path.exists(sock_path))
    check("socket 0660 (nunca acessivel a todos)",
          os.stat(sock_path).st_mode & 0o777 == 0o660)
    check("cc probe via socket real: desligado",
          cc.probe_ssh_rede(sock_path)["value"] == "desligado")
    check("cc acao liga e estado real vira ligado com endereco",
          cc._ssh_rede_action("idle", sock_path)() is None
          and cc.probe_ssh_rede(sock_path)["value"]
          == "ligado - dev@192.168.1.139:2222")
    check("cc probe on=True so quando live",
          cc.probe_ssh_rede(sock_path)["on"] is True)
    check("cc acao desliga",
          cc._ssh_rede_action("live", sock_path)() is None
          and cc.probe_ssh_rede(sock_path)["value"] == "desligado")
    # comando fora da lista fixa nao muda nada nem responde estado
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1)
        s.connect(sock_path)
        s.sendall(b"rm -rf /")
        try:
            resposta = s.recv(64)
        except OSError:
            resposta = b""
    check("comando nao fixo e ignorado", resposta == b"")

# sem servico: cartao indisponivel com motivo, sem acao
probe = cc.probe_ssh_rede("/nao/existe/toggle")
check("sem servico = offline/indisponivel com motivo",
      not probe["available"] and "nura-ssh-rede" in probe["reason"])
cards = cc.build_controls(None)
card = [c for c in cards if c.name == "SSH rede local"]
check("cartao SSH rede local registrado (toggle)",
      len(card) == 1 and card[0].kind == "toggle")
check("cartao sem servico/sem sysinfo: indisponivel, sem acao",
      card and not card[0].available and card[0].action is None
      and card[0].state is not True)
check("12 controles no total", len(cards) == 12, len(cards))

# --- unidades e instalador ------------------------------------------
def ler(nome):
    with open(os.path.join(PKG, nome)) as f:
        return f.read()


unit = ler("nura-ssh-rede.service")
check("unidade systemd roda como dev, nunca root",
      "User=dev" in unit and "User=root" not in unit)
check("unidade systemd aponta o servico instalado",
      "/usr/share/nura/ssh_rede_service.py" in unit)
check("unidade systemd runtime do socket",
      "RuntimeDirectory=nura/ssh-rede" in unit)
initd = ler("nura-ssh-rede.initd")
check("OpenRC roda como dev:dev", 'command_user="dev:dev"' in initd)
check("servico recusa root no codigo",
      "recusando rodar como root" in ler("ssh_rede_service.py"))

inst = ler("install-nura.sh")
for trecho in ("packaging/ssh_rede_service.py",
               "packaging/nura-ssh-rede.service",
               "packaging/nura-ssh-rede.initd",
               "systemctl enable nura-ssh-rede.service",
               'systemctl enable "$UNIT_PRIMARIO/nura-ssh-rede.service"',
               "rc-update add nura-ssh-rede default",
               '"$DEST/ssh_rede_service.py"',
               'FALTA: $dir/nura-ssh-rede.service',
               "authorized_keys NUNCA criado nem sobrescrito",
               "mkdir -p /home/dev/.ssh",
               "chmod 0700 /home/dev/.ssh",
               "for g in video render input audio",
               "sshd DESLIGADO ate o toggle"):
    check("instalador: " + trecho[:52], trecho in inst)

import subprocess  # noqa: E402
r = subprocess.run(["/bin/sh", os.path.join(PKG, "install-nura.sh"),
                    "--dry-run"], capture_output=True, text=True,
                   env=dict(os.environ, NURA_INSTALL_FREE_KB="999999999"),
                   timeout=30)
check("dry-run anuncia nura-ssh-rede habilitado e sshd desligado",
      r.returncode == 0 and "nura-ssh-rede" in r.stdout
      and "DESLIGADO" in r.stdout, r.stdout[-300:])

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

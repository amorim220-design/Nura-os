#!/usr/bin/python3 -IB
"""Broker de energia/carga do NurArm OS (A2).

Roda como root (configfs/sysfs de carga e reboot exigem), mas expoe
uma fronteira estreita e auditavel:

- socket Unix /run/nura/power.sock (0660), peercred: so dev/root;
- comandos fixos, uma linha: "status", "charge tomada",
  "charge desligar", "power reboot", "power poweroff";
- "power" e "charge" so aceitos de uid 0 -- na pratica, dos helpers
  /usr/bin/nura-power e /usr/bin/nura-charge-control chamados via
  sudoers estreito pelo desktop (dev). dev direto so le "status";
- sem shell em nenhum caminho; reboot/poweroff por argv absoluto;
- estado de carga publicado em /run/nura-wall/state no contrato que
  o desktop ja le (state=/updated=, estados conhecidos do cliente);
- estado desconhecido nunca liga carga (A12): sem controle sysfs
  conhecido e gravavel, "tomada" e recusado (falha fechada);
- sessao de tomada: ate 2 h, interrompe por temperatura, log
  limitado com rotacao simples.

O que so o aparelho confirma: quais nos sysfs comandam a carga no
NX591J (na coleta de 2026-12-16 nao havia bateria em
/sys/class/power_supply). A descoberta abaixo e conservadora: so
usa nos conhecidos de uma lista fechada; sem no, nao inventa.
Ver docs/BROKER-ENERGIA.md.
"""
import os
import pwd
import socket
import struct
import subprocess
import sys
import threading
import time

SOCKET_PATH = os.environ.get("NURA_POWER_SOCKET", "/run/nura/power.sock")
STATE_PATH = os.environ.get("NURA_CHARGE_STATE", "/run/nura-wall/state")
LOG_PATH = os.environ.get("NURA_POWER_LOG", "/var/log/nura-power.log")
SYSFS_ROOT = os.environ.get("NURA_SYSFS_ROOT", "/sys")
SESSION_SECONDS = 2 * 60 * 60
TEMP_LIMIT_MC = 55000
LOG_MAX_BYTES = 64 * 1024

# Nos sysfs conhecidos para limitar/desligar carga (lista fechada).
# (padrao relativo a SYSFS_ROOT, valor_liga, valor_desliga)
CHARGE_CONTROLS = (
    ("class/power_supply/battery/charge_control_end_threshold", "100", "80"),
    ("class/power_supply/battery/input_current_limit", "700000", "0"),
    ("class/power_supply/usb/input_current_limit", "700000", "0"),
)

KNOWN_STATES = ("ativo", "iniciando", "interrompido",
                "restauracao_pendente", "tempo_encerrado", "desligado")


def _log(msg):
    line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        if os.path.getsize(LOG_PATH) > LOG_MAX_BYTES:
            os.replace(LOG_PATH, LOG_PATH + ".1")
    except OSError:
        pass
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        print(line, file=sys.stderr, end="")


def _dev_uid():
    try:
        return pwd.getpwnam("dev").pw_uid
    except KeyError:
        return None


def peer_uid(conn):
    creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                            struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)
    return uid


class Broker:
    def __init__(self, sysfs_root=SYSFS_ROOT, state_path=STATE_PATH,
                 runner=subprocess.run, clock=time.monotonic,
                 wall=time.clock_gettime, dev_uid=None):
        self.sysfs_root = sysfs_root
        self.state_path = state_path
        self.runner = runner
        self.clock = clock
        self.wall = wall
        self.state = "desligado"
        self.deadline = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # None = resolve o uid do dev no sistema (producao); testes
        # injetam o uid do processo para exercitar o peercred real.
        self.dev_uid = dev_uid

    # -- carga ----------------------------------------------------
    def _control(self):
        for rel, on, off in CHARGE_CONTROLS:
            path = os.path.join(self.sysfs_root, rel)
            if os.path.isfile(path) and os.access(path, os.W_OK):
                return path, on, off
        return None

    def _publish(self):
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            updated = self.wall(getattr(time, "CLOCK_BOOTTIME",
                                        time.CLOCK_MONOTONIC))
            with open(tmp, "w", encoding="ascii") as fh:
                fh.write("state=%s\nupdated=%.3f\n" % (self.state, updated))
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.state_path)
        except OSError as exc:
            _log("falha ao publicar estado: %s" % exc)

    def _temp_mc(self):
        base = os.path.join(self.sysfs_root, "class/thermal")
        hottest = None
        try:
            names = os.listdir(base)
        except OSError:
            return None
        for name in names:
            try:
                with open(os.path.join(base, name, "temp")) as fh:
                    value = int(fh.read().strip())
            except (OSError, ValueError):
                continue
            hottest = value if hottest is None else max(hottest, value)
        return hottest

    def charge(self, action):
        with self._lock:
            if action == "desligar":
                return self._charge_off("desligado")
            if action != "tomada":
                return "erro acao invalida"
            if self.state in ("ativo", "iniciando"):
                return "ok ja ativo"
            if self.state not in ("desligado", "tempo_encerrado",
                                  "interrompido"):
                # A12: estado desconhecido/pendente nunca liga.
                return "erro estado %s nao permite ligar" % self.state
            control = self._control()
            if control is None:
                # Falha fechada: sem no conhecido, nao comanda hardware.
                _log("tomada recusado: nenhum controle sysfs conhecido")
                return "erro controle de carga nao encontrado"
            temp = self._temp_mc()
            if temp is not None and temp >= TEMP_LIMIT_MC:
                self.state = "interrompido"
                self._publish()
                return "erro temperatura alta"
            self.state = "iniciando"
            self._publish()
            path, on, _off = control
            try:
                with open(path, "w", encoding="ascii") as fh:
                    fh.write(on + "\n")
            except OSError as exc:
                self.state = "restauracao_pendente"
                self._publish()
                _log("falha ao ligar carga: %s" % exc)
                return "erro %s" % exc
            self.state = "ativo"
            self.deadline = self.clock() + SESSION_SECONDS
            self._publish()
            _log("carga tomada ativa (controle %s)" % path)
            return "ok ativo"

    def _charge_off(self, final_state):
        control = self._control()
        if control is not None:
            path, _on, off = control
            try:
                with open(path, "w", encoding="ascii") as fh:
                    fh.write(off + "\n")
            except OSError as exc:
                self.state = "restauracao_pendente"
                self.deadline = None
                self._publish()
                _log("falha ao desligar carga: %s" % exc)
                return "erro %s" % exc
        self.state = final_state
        self.deadline = None
        self._publish()
        _log("carga %s" % final_state)
        return "ok %s" % final_state

    def tick(self):
        """Vigias da sessao: prazo e temperatura."""
        with self._lock:
            if self.state != "ativo":
                return
            temp = self._temp_mc()
            if temp is not None and temp >= TEMP_LIMIT_MC:
                self._charge_off("interrompido")
            elif self.deadline is not None and self.clock() >= self.deadline:
                self._charge_off("tempo_encerrado")
            else:
                self._publish()  # mantem updated fresco p/ o cliente

    # -- energia --------------------------------------------------
    def power(self, action):
        if action not in ("reboot", "poweroff"):
            return "erro acao invalida"
        binary = "/sbin/reboot" if action == "reboot" else "/sbin/poweroff"
        _log("power %s solicitado" % action)
        try:
            result = self.runner([binary], capture_output=True,
                                 text=True, timeout=4)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "erro %s" % exc
        if result.returncode:
            return "erro codigo %s" % result.returncode
        return "ok %s" % action

    # -- protocolo ------------------------------------------------
    def handle(self, line, uid):
        parts = line.strip().split()
        dev = self.dev_uid if self.dev_uid is not None else _dev_uid()
        if uid not in (0, dev):
            return "erro nao autorizado"
        if parts == ["status"]:
            return "ok state=%s" % self.state
        if len(parts) == 2 and parts[0] == "charge":
            if uid != 0:
                return "erro charge exige helper (sudo)"
            return self.charge(parts[1])
        if len(parts) == 2 and parts[0] == "power":
            if uid != 0:
                return "erro power exige helper (sudo)"
            return self.power(parts[1])
        return "erro comando invalido"

    def serve(self, socket_path=SOCKET_PATH):
        os.makedirs(os.path.dirname(socket_path), exist_ok=True)
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(socket_path)
        os.chmod(socket_path, 0o660)
        srv.listen(8)
        srv.settimeout(1.0)
        self._publish()
        _log("broker ouvindo em %s" % socket_path)
        while not self._stop.is_set():
            self.tick()
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(4)
                try:
                    uid = peer_uid(conn)
                    data = conn.recv(256).decode("ascii", "strict")
                    reply = self.handle(data, uid)
                except (OSError, UnicodeDecodeError) as exc:
                    reply = "erro %s" % exc
                try:
                    conn.sendall((reply + "\n").encode("ascii"))
                except OSError:
                    pass
        srv.close()


def main():
    if os.geteuid() != 0 and "NURA_POWER_SOCKET" not in os.environ:
        print("power_broker precisa de root", file=sys.stderr)
        return 1
    Broker().serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

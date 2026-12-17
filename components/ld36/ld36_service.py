#!/usr/bin/env python3
"""Servico persistente de espelhamento LD36 (botao "Espelhar na TV").

Antes, o espelhamento so existia em RAM: um controlador temporario de
laboratorio escutava em /run/nura/ld36-live.sock e o botao sumia ao
reiniciar. Este servico e a peca persistente: instalado pelo
install-nura.sh em /usr/share/nura/ld36, sobe no boot como root
(configfs do gadget USB exige root) e expoe o mesmo protocolo de
socket que tv_control.py/tv_combined.py ja falam:

    status -> idle|starting|live|stopping|blocked|error
    start  -> starting (ou o estado atual, se ja houver sessao)
    stop   -> stopping|idle

Fronteira de privilegio: o desktop roda como dev, sem sudo. Ele so
conversa com este socket; quem configura o gadget e o servico. O
socket aceita apenas o uid do desktop (LD36_DESKTOP_UID, padrao: conta
"dev") e root, conferidos por SO_PEERCRED. Nenhum comando do cliente
vira shell, caminho ou argumento: sao tres palavras fixas.

A sessao em si reaproveita trial_ep0.py (negociacao AOA/FunctionFS,
restauracao do perfil USB no finally) em modo continuo
(LD36_CONTINUOUS=1, captura adaptativa). Parar = SIGTERM no filho,
que restaura o gadget base antes de sair. Se o filho morrer sozinho,
o estado vira "error" e o botao oferece tentar de novo.
"""
import os
import pwd
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SOCKET = '/run/nura/ld36-live.sock'
STATES = ('idle', 'starting', 'live', 'stopping', 'blocked', 'error')
COMMANDS = ('status', 'start', 'stop')


def desktop_uid():
    raw = os.environ.get('LD36_DESKTOP_UID')
    if raw:
        return int(raw)
    return pwd.getpwnam('dev').pw_uid


class Session:
    """Maquina de estados da sessao, com o filho injetavel p/ teste."""

    def __init__(self, spawn=None, gadget_ready=None):
        self._spawn = spawn or self._spawn_real
        self._gadget_ready = gadget_ready or self._gadget_ready_real
        self._lock = threading.Lock()
        self._proc = None
        self._state = 'idle'
        self._reader = None

    # -- filho real -------------------------------------------------
    def _spawn_real(self):
        env = dict(os.environ)
        env.update(
            LD36_SCREEN='1',
            LD36_CONTINUOUS='1',
            LD36_NO_TIMER='1',   # o servico e o supervisor/rollback
            LD36_DESKTOP_UID=str(desktop_uid()),
        )
        return subprocess.Popen(
            ['/usr/bin/python3', '-B',
             os.path.join(HERE, 'trial_ep0.py'), 'live'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, cwd=HERE, start_new_session=True)

    @staticmethod
    def _gadget_ready_real():
        # Mesmo pre-requisito que trial_ep0.run() exige: gadget base
        # ligado no controlador e nenhum trial anterior pendurado.
        base = '/sys/kernel/config/usb_gadget/nura_usb/UDC'
        try:
            with open(base) as f:
                bound = f.read().strip()
        except OSError:
            return False
        return bool(bound) and not os.path.exists(
            '/sys/kernel/config/usb_gadget/ld36_trial')

    # -- estado -----------------------------------------------------
    def state(self):
        with self._lock:
            return self._state

    def _set(self, state):
        with self._lock:
            self._state = state

    def _watch(self, proc):
        """Le a saida do filho: 'mode'/'screen frames' => live."""
        try:
            for raw in proc.stdout:
                line = raw.decode('utf-8', 'replace').strip()
                print('ld36:', line, flush=True)
                if line.startswith(('mode ', 'screen frames')):
                    if self.state() == 'starting':
                        self._set('live')
        except (OSError, ValueError):
            pass
        proc.wait()
        with self._lock:
            if self._proc is proc:
                self._proc = None
                # Saida pedida (stopping) volta a idle; morte sozinha
                # e erro visivel no botao, nunca "live" falso.
                self._state = ('idle' if self._state == 'stopping'
                               else 'error')

    # -- comandos ---------------------------------------------------
    def start(self):
        with self._lock:
            if self._state in ('starting', 'live'):
                return self._state
            if self._state == 'stopping':
                return 'stopping'
        if not self._gadget_ready():
            self._set('blocked')
            return 'blocked'
        try:
            proc = self._spawn()
        except OSError as exc:
            print('ld36: spawn falhou:', exc, flush=True)
            self._set('error')
            return 'error'
        with self._lock:
            self._proc = proc
            self._state = 'starting'
        self._reader = threading.Thread(
            target=self._watch, args=(proc,), daemon=True)
        self._reader.start()
        return 'starting'

    def stop(self):
        with self._lock:
            proc, state = self._proc, self._state
            if proc is None:
                self._state = 'idle'
                return 'idle'
            self._state = 'stopping'
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            try:
                proc.terminate()
            except OSError:
                pass
        return 'stopping'

    def request(self, cmd):
        if cmd == 'start':
            return self.start()
        if cmd == 'stop':
            return self.stop()
        return self.state()


def _peer_uid(conn):
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                           struct.calcsize('3i'))
    _pid, uid, _gid = struct.unpack('3i', cred)
    return uid


def serve(path=DEFAULT_SOCKET, session=None, allowed_uids=None):
    session = session or Session()
    if allowed_uids is None:
        allowed_uids = {0, desktop_uid()}
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX)
    # umask antes do bind: o socket nunca nasce acessivel a todos.
    old = os.umask(0o117)
    try:
        srv.bind(path)
    finally:
        os.umask(old)
    try:
        os.chown(path, 0, pwd.getpwnam('dev').pw_gid)
    except (KeyError, PermissionError, OSError):
        pass
    os.chmod(path, 0o660)
    srv.listen(4)
    print('ld36 service em', path, flush=True)
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                if _peer_uid(conn) not in allowed_uids:
                    continue
                conn.settimeout(2)
                cmd = conn.recv(32).decode('ascii').strip()
                if cmd not in COMMANDS:
                    continue
                conn.sendall(session.request(cmd).encode('ascii'))
            except (OSError, UnicodeError):
                continue


if __name__ == '__main__':
    if len(sys.argv) > 2:
        raise SystemExit('uso: ld36_service.py [socket]')
    serve(sys.argv[1] if len(sys.argv) == 2 else DEFAULT_SOCKET)

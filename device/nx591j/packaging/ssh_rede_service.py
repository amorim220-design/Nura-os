#!/usr/bin/env python3
"""Servico "SSH rede local": sshd extra so na rede Wi-Fi, como dev.

Contexto: o sshd de fabrica do NurArm escuta so em 127.0.0.1 e no
endereco USB NCM (172.16.42.1). Com o Nubia ligado na TV pelo LD36 a
unica porta USB esta ocupada e o diagnostico pela rede local dependia
de script manual em RAM (IP fixo no script, sudo, some no reboot).

Este servico e a peca persistente, sem privilegio:

  - roda como o usuario "dev" (nunca root; recusa subir como root);
  - expoe socket Unix /run/nura/ssh-rede/toggle com tres comandos
    fixos (status/start/stop), peercred: so o proprio uid, o uid do
    desktop (NURA_SSH_REDE_DESKTOP_UID) e root;
  - nasce DESLIGADO: o sshd filho so sobe com "start" (toggle do
    Control Center) e para com "stop". Habilitar a unidade no boot
    nao abre porta nenhuma;
  - descobre o IPv4 atual da wlan0 (ioctl SIOCGIFADDR, sem depender
    de `ip`) e escuta SOMENTE nesse endereco, porta 2222 -- nunca
    0.0.0.0. IP publico/loopback/link-local e recusado (blocked);
  - se o IP da wlan0 mudar ou sumir com o sshd no ar, reinicia o
    filho no endereco novo ou para e volta a blocked: nunca fica
    escutando num endereco velho;
  - autenticacao so por chave publica de ~dev/.ssh/authorized_keys
    (sem senha, sem PAM, sem root, AllowUsers dev). Sem chave
    autorizada valida o estado e blocked, nao um sshd aberto;
  - chave de host ed25519 propria e persistente em
    /var/lib/nura/ssh-rede (gerada como dev na primeira ligacao),
    para o fingerprint nao mudar a cada boot.

Protocolo do socket (uma linha):
    status -> idle | live <ip>:<porta> | blocked <motivo> | error
    start  -> idem (estado real depois da tentativa)
    stop   -> idle
Motivos de blocked: sem-ip-wlan0, ip-nao-local, sem-sshd,
sem-chave-autorizada.
"""
import fcntl
import ipaddress
import os
import pwd
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading

try:
    import nura_log
except ImportError:  # repo sem instalar: helper vive em v9/src
    for _cand in ("/usr/share/nura/src",
                  os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "v9", "src")):
        if os.path.isfile(os.path.join(_cand, "nura_log.py")):
            sys.path.insert(0, _cand)
            break
    import nura_log


def _log(line):
    nura_log.write_log('ssh-rede', line)


SOCKET_PATH = os.environ.get(
    'NURA_SSH_REDE_SOCKET', '/run/nura/ssh-rede/toggle')
STATE_DIR = os.environ.get(
    'NURA_SSH_REDE_STATE', '/var/lib/nura/ssh-rede')
IFACE = os.environ.get('NURA_SSH_REDE_IFACE', 'wlan0')
PORT = int(os.environ.get('NURA_SSH_REDE_PORT', '2222'))
USER = os.environ.get('NURA_SSH_REDE_USER', 'dev')
COMMANDS = ('status', 'start', 'stop')
STATES = ('idle', 'live', 'blocked', 'error')
SSHD_CANDIDATES = ('/usr/sbin/sshd', '/usr/sbin/sshd.pam',
                   '/usr/bin/sshd', '/usr/bin/sshd.pam')


def discover_ipv4(iface=IFACE):
    """IPv4 atual da interface via ioctl; None se nao houver.

    Sem shell e sem `ip`: SIOCGIFADDR no socket. Interface ausente,
    sem endereco ou ioctl recusado devolvem None (blocked honesto).
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = struct.pack('256s', iface[:15].encode('ascii'))
        result = fcntl.ioctl(sock.fileno(), 0x8915, packed)  # SIOCGIFADDR
        return socket.inet_ntoa(result[20:24])
    except (OSError, UnicodeError):
        return None
    finally:
        sock.close()


def is_local_ipv4(text):
    """So RFC1918: rede local de verdade, nunca endereco publico."""
    try:
        addr = ipaddress.IPv4Address(text)
    except (ipaddress.AddressValueError, ValueError):
        return False
    return bool(addr.is_private and not addr.is_loopback
                and not addr.is_link_local and not addr.is_unspecified)


def find_sshd(override=None):
    if override:
        return override if os.access(override, os.X_OK) else None
    env = os.environ.get('NURA_SSH_REDE_SSHD')
    if env:
        return env if os.access(env, os.X_OK) else None
    for cand in SSHD_CANDIDATES:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which('sshd') or shutil.which('sshd.pam')


def authorized_keys_path(user=USER):
    env = os.environ.get('NURA_SSH_REDE_AUTHORIZED_KEYS')
    if env:
        return env
    try:
        home = pwd.getpwnam(user).pw_dir
    except KeyError:
        home = '/home/' + user
    return os.path.join(home, '.ssh', 'authorized_keys')


def authorized_keys_ok(path, allowed_owners):
    """Chave autorizada existe, nao esta vazia e nao e gravavel por
    grupo/outros. Dono aceito: dev, root ou o uid da sessao desktop
    (no Nubia a sessao roda com uid 10000 e /etc/passwd diz dev=1000;
    e por isso que o sshd_config usa StrictModes no -- a conferencia
    de dono/permissao e feita aqui, antes de subir o filho)."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    if st.st_size == 0 or st.st_mode & 0o022:
        return False
    return st.st_uid in allowed_owners


def sshd_config(ip, port, state_dir, user, keys_path):
    """Config fechada: so o IP da wlan0, so chave, so dev, sem PAM."""
    return (
        '# Gerado por ssh_rede_service.py; nao editar (reescrito a\n'
        '# cada start com o IP atual da wlan0).\n'
        'Port %d\n'
        'AddressFamily inet\n'
        'ListenAddress %s\n'
        'HostKey %s\n'
        'AuthorizedKeysFile %s\n'
        'PubkeyAuthentication yes\n'
        'AuthenticationMethods publickey\n'
        'PasswordAuthentication no\n'
        'KbdInteractiveAuthentication no\n'
        'UsePAM no\n'
        'PermitRootLogin no\n'
        'AllowUsers %s\n'
        # StrictModes no de proposito: dono do home no Nubia e o uid
        # da sessao (10000), nao o uid do passwd (1000). Quem confere
        # dono/permissao do authorized_keys e este servico, antes.
        'StrictModes no\n'
        'X11Forwarding no\n'
        'AllowTcpForwarding no\n'
        'AllowAgentForwarding no\n'
        'MaxAuthTries 3\n'
        'LoginGraceTime 30\n'
        'ClientAliveInterval 60\n'
        'ClientAliveCountMax 3\n'
        'PidFile %s\n'
        'Subsystem sftp internal-sftp\n'
        % (port, ip, os.path.join(state_dir, 'ssh_host_ed25519_key'),
           keys_path, user, os.path.join(state_dir, 'sshd.pid')))


class SshRede(object):
    """Maquina de estados com dependencias injetaveis p/ teste."""

    def __init__(self, discover=None, spawn=None, run=None,
                 sshd=None, state_dir=STATE_DIR, user=USER, port=PORT,
                 keys_path=None, allowed_owners=None):
        self._discover = discover or (lambda: discover_ipv4())
        self._spawn = spawn or self._spawn_real
        self._run = run or self._run_real
        self._sshd_override = sshd
        self.state_dir = state_dir
        self.user = user
        self.port = int(port)
        self.keys_path = keys_path or authorized_keys_path(user)
        if allowed_owners is None:
            allowed_owners = {os.geteuid(), 0}
            desktop = os.environ.get('NURA_SSH_REDE_DESKTOP_UID')
            if desktop and desktop.isdigit():
                allowed_owners.add(int(desktop))
        self.allowed_owners = set(allowed_owners)
        self._lock = threading.Lock()
        self._proc = None
        self._ip = None
        self._state = 'idle'
        self._reason = ''

    # -- processos reais --------------------------------------------
    @staticmethod
    def _spawn_real(argv):
        return subprocess.Popen(
            argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            start_new_session=True)

    @staticmethod
    def _run_real(argv):
        proc = subprocess.run(argv, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=15)
        return proc.returncode, proc.stderr.decode('utf-8', 'replace')

    # -- estado ------------------------------------------------------
    def _reply(self):
        if self._state == 'live' and self._ip:
            return 'live %s:%d' % (self._ip, self.port)
        if self._state == 'blocked' and self._reason:
            return 'blocked %s' % self._reason
        return self._state

    def _blocked(self, reason):
        if self._state != 'blocked' or self._reason != reason:
            _log('blocked ' + reason)
        self._state = 'blocked'
        self._reason = reason
        self._ip = None
        return self._reply()

    def _child_alive(self):
        return self._proc is not None and self._proc.poll() is None

    def _stop_child(self):
        proc, self._proc = self._proc, None
        self._ip = None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def _ensure_host_key(self):
        key = os.path.join(self.state_dir, 'ssh_host_ed25519_key')
        if os.path.isfile(key):
            return True
        keygen = shutil.which('ssh-keygen') or '/usr/bin/ssh-keygen'
        try:
            rc, err = self._run([keygen, '-t', 'ed25519', '-N', '',
                                 '-f', key])
        except (OSError, subprocess.TimeoutExpired) as exc:
            _log('ssh-keygen falhou: %s' % exc)
            return False
        if rc != 0:
            _log('ssh-keygen falhou: %s' % err.strip())
            return False
        try:
            os.chmod(key, 0o600)
        except OSError:
            pass
        return True

    def _start_locked(self):
        if self._child_alive():
            return self._reply()
        self._stop_child()
        # Chave primeiro: sem chave o status ja diz blocked
        # sem-chave-autorizada (refresh); start nao pode dizer outro
        # motivo para o mesmo estado (CANDW: coleta idle x cartao
        # blocked, dois estados para uma realidade).
        if not authorized_keys_ok(self.keys_path, self.allowed_owners):
            return self._blocked('sem-chave-autorizada')
        ip = self._discover()
        if not ip:
            return self._blocked('sem-ip-wlan0')
        if not is_local_ipv4(ip):
            return self._blocked('ip-nao-local')
        sshd = find_sshd(self._sshd_override)
        if not sshd:
            return self._blocked('sem-sshd')
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            os.chmod(self.state_dir, 0o700)
        except OSError as exc:
            _log('state dir: %s' % exc)
            self._state, self._reason = 'error', ''
            return self._reply()
        if not self._ensure_host_key():
            self._state, self._reason = 'error', ''
            return self._reply()
        config = os.path.join(self.state_dir, 'sshd_config')
        try:
            with open(config, 'w') as f:
                f.write(sshd_config(ip, self.port, self.state_dir,
                                    self.user, self.keys_path))
            os.chmod(config, 0o600)
        except OSError as exc:
            _log('config: %s' % exc)
            self._state, self._reason = 'error', ''
            return self._reply()
        # Valida antes de subir: config invalida vira error visivel,
        # nunca um "live" inventado.
        try:
            rc, err = self._run([sshd, '-t', '-f', config])
        except (OSError, subprocess.TimeoutExpired) as exc:
            _log('sshd -t falhou: %s' % exc)
            rc, err = 1, str(exc)
        if rc != 0:
            _log('config recusada: %s' % err.strip())
            self._state, self._reason = 'error', ''
            return self._reply()
        try:
            self._proc = self._spawn([sshd, '-D', '-e', '-f', config])
        except OSError as exc:
            _log('sshd nao subiu: %s' % exc)
            self._state, self._reason = 'error', ''
            return self._reply()
        self._ip = ip
        self._state, self._reason = 'live', ''
        _log('sshd dev em %s:%d (so rede local)' % (ip, self.port))
        return self._reply()

    def refresh(self):
        """Reconcilia com a realidade: filho morto, IP trocado/sumido.

        Fora de live, sem chave autorizada o estado e blocked
        sem-chave-autorizada desde o nascimento (nunca idle com o
        cartao dizendo blocked); quando a chave aparece, volta a
        idle sozinho, sem precisar de start para descobrir.
        """
        with self._lock:
            if self._state != 'live':
                if not authorized_keys_ok(self.keys_path,
                                          self.allowed_owners):
                    return self._blocked('sem-chave-autorizada')
                if (self._state == 'blocked'
                        and self._reason == 'sem-chave-autorizada'):
                    self._state, self._reason = 'idle', ''
                return self._reply()
            if not self._child_alive():
                _log('sshd filho morreu; estado error')
                self._proc, self._ip = None, None
                self._state, self._reason = 'error', ''
                return self._reply()
            ip = self._discover()
            if ip != self._ip:
                _log('IP da wlan0 mudou (%s -> %s); reancorando'
                     % (self._ip, ip))
                self._stop_child()
                self._state, self._reason = 'idle', ''
                return self._start_locked()
            return self._reply()

    def request(self, cmd):
        if cmd == 'status':
            return self.refresh()
        with self._lock:
            if cmd == 'start':
                if self._state == 'live' and self._child_alive():
                    return self._reply()
                return self._start_locked()
            if cmd == 'stop':
                self._stop_child()
                self._state, self._reason = 'idle', ''
                if not authorized_keys_ok(self.keys_path,
                                          self.allowed_owners):
                    return self._blocked('sem-chave-autorizada')
                return self._reply()
        return self._reply()


def _peer_uid(conn):
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                           struct.calcsize('3i'))
    _pid, uid, _gid = struct.unpack('3i', cred)
    return uid


def allowed_uids():
    uids = {os.geteuid(), 0}
    desktop = os.environ.get('NURA_SSH_REDE_DESKTOP_UID')
    if desktop and desktop.isdigit():
        uids.add(int(desktop))
    return uids


def serve(path=SOCKET_PATH, service=None, uids=None):
    service = service or SshRede()
    uids = allowed_uids() if uids is None else set(uids)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX)
    # umask antes do bind: o socket nunca nasce acessivel a todos.
    # 0660 + peercred: desktop (grupo dev) fala, resto nao.
    old = os.umask(0o117)
    try:
        srv.bind(path)
    finally:
        os.umask(old)
    os.chmod(path, 0o660)
    srv.listen(4)
    srv.settimeout(5.0)
    _log('toggle em %s (sshd desligado ate start)' % path)
    while True:
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            service.refresh()   # IP trocou com sshd no ar: reancora
            continue
        with conn:
            try:
                if _peer_uid(conn) not in uids:
                    continue
                conn.settimeout(2)
                cmd = conn.recv(32).decode('ascii').strip()
                if cmd not in COMMANDS:
                    continue
                conn.sendall(service.request(cmd).encode('ascii'))
            except (OSError, UnicodeError):
                continue


def main():
    if os.geteuid() == 0:
        # sshd como root nao e este servico: sem root, so dev.
        _log('recusando rodar como root; a unidade deve usar User=dev')
        return 1
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    serve()
    return 0


if __name__ == '__main__':
    sys.exit(main())

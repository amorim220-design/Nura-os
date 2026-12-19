#!/usr/bin/env python3
"""Servico "Modo jogo": alto desempenho com trava termica segura.

Cartao do Control Center para jogos nativos: liga o governor
"performance" nas CPUs online e mostra o estado REAL da GPU
(render node presente ou nao). Nasce DESLIGADO a cada boot; so o
toggle do dono liga. Segurancas, sem excecao:

  - recusa ligar com qualquer zona termica >= 55 C (blocked
    superaquecido) ou bateria < 30% sem carregador (blocked
    bateria-baixa) -- o bootloop de 17/12/2026 foi GPU com bateria
    baixa; desempenho nunca vale um aparelho que nao volta;
  - vigia a temperatura enquanto ligado: >= 60 C restaura os
    governors anteriores sozinho e volta a blocked (o dono religa
    quando esfriar; nunca religa sozinho);
  - restaura EXATAMENTE os governors anteriores ao desligar, ao
    superaquecer e ao receber SIGTERM;
  - GPU: este servico NAO liga a GPU (isso e device tree/imagem,
    com validacao fisica propria). Ele so reporta a GPU real
    (nura_gpu: no da Adreno habilitado no DT E render node; o
    render node do display msm existe mesmo com a GPU disabled
    e nao conta); sem GPU o modo jogo e CPU, e o cartao diz isso.
  - socket Unix com tres comandos fixos (status/start/stop),
    peercred: root, o proprio uid e o uid do desktop (dev).
    Roda como root so porque scaling_governor exige; o desktop
    continua dev, sem sudo geral.

Log proprio em /run/nura/game-mode.log (nura_log; o journal do
aparelho nao sobe). Protocolo (uma linha):
    status -> idle|live|blocked <motivo>|error, seguido de
              " gpu=on|gpu=off temp=<C|->
    start/stop -> idem, estado real depois da tentativa
"""
import os
import signal
import socket
import struct
import sys
import threading

try:
    import nura_log
    import nura_gpu
except ImportError:  # repo sem instalar: helpers vivem em v9/src
    for _cand in ("/usr/share/nura/src",
                  os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "v9", "src")):
        if os.path.isfile(os.path.join(_cand, "nura_log.py")):
            sys.path.insert(0, _cand)
            break
    import nura_log
    try:
        import nura_gpu
    except ImportError:
        nura_gpu = None  # instalacao parcial: gpu=off, nunca inventa


def _log(line):
    nura_log.write_log("game-mode", line)


SOCKET_PATH = os.environ.get(
    'NURA_GAME_MODE_SOCKET', '/run/nura/game-mode/toggle')
SYS_ROOT = os.environ.get('NURA_GAME_MODE_SYS', '/sys')
PROC_ROOT = os.environ.get('NURA_GAME_MODE_PROC', '/proc')
COMMANDS = ('status', 'start', 'stop')
STATES = ('idle', 'live', 'blocked', 'error')
TEMP_START_MAX_C = 55.0
TEMP_STOP_C = 60.0
BATTERY_MIN_PCT = 30
WATCH_INTERVAL_S = 5.0


def _read(path):
    try:
        with open(path, 'r', errors='replace') as f:
            return f.read().strip()
    except OSError:
        return None


def cpu_governors(sys_root=SYS_ROOT):
    """[(caminho_scaling_governor, atual, disponiveis)] das CPUs."""
    base = os.path.join(sys_root, 'devices', 'system', 'cpu')
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for name in names:
        if not (name.startswith('cpu') and name[3:].isdigit()):
            continue
        freq = os.path.join(base, name, 'cpufreq')
        gov = os.path.join(freq, 'scaling_governor')
        current = _read(gov)
        if current is None:
            continue
        available = (_read(os.path.join(
            freq, 'scaling_available_governors')) or '').split()
        out.append((gov, current, available))
    return out


def max_temp_c(sys_root=SYS_ROOT):
    """Maior temperatura das zonas termicas (C) ou None."""
    base = os.path.join(sys_root, 'class', 'thermal')
    best = None
    try:
        names = os.listdir(base)
    except OSError:
        return None
    for name in names:
        if not name.startswith('thermal_zone'):
            continue
        raw = _read(os.path.join(base, name, 'temp'))
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        # sysfs termico e miligraus; alguns drivers dao graus.
        temp = value / 1000.0 if abs(value) > 200 else value
        if best is None or temp > best:
            best = temp
    return best


def battery(sys_root=SYS_ROOT):
    """(percentual, carregando) ou (None, False) sem bateria legivel."""
    base = os.path.join(sys_root, 'class', 'power_supply')
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None, False
    for name in names:
        kind = _read(os.path.join(base, name, 'type'))
        if kind != 'Battery':
            continue
        raw = _read(os.path.join(base, name, 'capacity'))
        try:
            pct = int(float(raw))
        except (TypeError, ValueError):
            continue
        status = (_read(os.path.join(base, name, 'status')) or '')
        return pct, status.lower() in ('charging', 'full')
    return None, False


def gpu_present(sys_root=SYS_ROOT, dev_root='/dev',
                proc_root=PROC_ROOT):
    """GPU real: Adreno habilitada no DT e render node (nura_gpu).

    Render node sozinho nao basta: o display msm registra um mesmo
    com a GPU disabled no DT, e era isso que fazia gpu=on mentir."""
    if nura_gpu is None:
        return False
    return nura_gpu.gpu_present(sys_root, dev_root, proc_root)


class GameMode(object):
    """Maquina de estados com dependencias injetaveis p/ teste."""

    def __init__(self, sys_root=SYS_ROOT, dev_root='/dev',
                 proc_root=PROC_ROOT,
                 governors=None, temp=None, batt=None, gpu=None,
                 write=None):
        self.sys_root = sys_root
        self.dev_root = dev_root
        self.proc_root = proc_root
        self._governors = governors or (
            lambda: cpu_governors(sys_root))
        self._temp = temp or (lambda: max_temp_c(sys_root))
        self._batt = batt or (lambda: battery(sys_root))
        self._gpu = gpu or (lambda: gpu_present(sys_root, dev_root,
                                                proc_root))
        self._write = write or self._write_real
        self._lock = threading.Lock()
        self._state = 'idle'
        self._reason = ''
        self._previous = []      # [(caminho, governor anterior)]

    @staticmethod
    def _write_real(path, value):
        with open(path, 'w') as f:
            f.write(value)

    def _reply(self):
        temp = self._temp()
        detail = 'gpu=%s temp=%s' % (
            'on' if self._gpu() else 'off',
            ('%.0f' % temp) if temp is not None else '-')
        if self._state == 'blocked' and self._reason:
            return 'blocked %s %s' % (self._reason, detail)
        return '%s %s' % (self._state, detail)

    def _blocked(self, reason):
        if self._state != 'blocked' or self._reason != reason:
            _log('blocked ' + reason)
        self._state, self._reason = 'blocked', reason
        return self._reply()

    def _restore_locked(self):
        errors = []
        for path, value in self._previous:
            try:
                self._write(path, value)
            except OSError as exc:
                errors.append('%s: %s' % (path, exc))
        self._previous = []
        return errors

    def _start_locked(self):
        if self._state == 'live':
            return self._reply()
        temp = self._temp()
        if temp is not None and temp >= TEMP_START_MAX_C:
            return self._blocked('superaquecido')
        pct, charging = self._batt()
        if pct is not None and pct < BATTERY_MIN_PCT and not charging:
            return self._blocked('bateria-baixa')
        cpus = self._governors()
        usable = [(p, cur) for p, cur, avail in cpus
                  if 'performance' in avail]
        if not usable:
            return self._blocked('sem-governor-performance')
        previous, errors = [], []
        for path, current in usable:
            try:
                self._write(path, 'performance')
                previous.append((path, current))
            except OSError as exc:
                errors.append('%s: %s' % (path, exc))
        if errors:
            # Falha parcial nunca vira "live": desfaz o que deu.
            self._previous = previous
            self._restore_locked()
            _log('governor recusado: ' + '; '.join(errors))
            self._state, self._reason = 'error', ''
            return self._reply()
        self._previous = previous
        self._state, self._reason = 'live', ''
        _log('performance em %d CPUs (gpu=%s)'
             % (len(previous), 'on' if self._gpu() else 'off'))
        return self._reply()

    def _stop_locked(self, reason=''):
        errors = self._restore_locked()
        if errors:
            _log('restaurar falhou: ' + '; '.join(errors))
            self._state, self._reason = 'error', ''
            return self._reply()
        if reason:
            return self._blocked(reason)
        self._state, self._reason = 'idle', ''
        return self._reply()

    def refresh(self):
        """Vigia termica: >= TEMP_STOP_C desliga e restaura sozinho."""
        with self._lock:
            if self._state == 'live':
                temp = self._temp()
                if temp is not None and temp >= TEMP_STOP_C:
                    _log('%.0f C; desligando e restaurando governors'
                         % temp)
                    return self._stop_locked('superaquecido')
            return self._reply()

    def request(self, cmd):
        if cmd == 'status':
            return self.refresh()
        with self._lock:
            if cmd == 'start':
                return self._start_locked()
            if cmd == 'stop':
                return self._stop_locked()
        return self._reply()

    def shutdown(self):
        with self._lock:
            if self._previous:
                self._restore_locked()


def _peer_uid(conn):
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                           struct.calcsize('3i'))
    _pid, uid, _gid = struct.unpack('3i', cred)
    return uid


def allowed_uids():
    uids = {os.geteuid(), 0}
    desktop = os.environ.get('NURA_GAME_MODE_DESKTOP_UID')
    if desktop and desktop.isdigit():
        uids.add(int(desktop))
    return uids


def fix_runtime_dir(directory):
    """Diretorio do socket atravessavel pelo desktop (grupo dev).

    CANDW 19/12/2026: RuntimeDirectoryGroup nao existe no systemd
    262 do aparelho; sem isto o diretorio nasce root:root 0750 e o
    desktop leva PermissionError antes de chegar ao socket.
    """
    os.makedirs(directory, exist_ok=True)
    os.chmod(directory, 0o750)
    try:
        import grp
        os.chown(directory, -1, grp.getgrnam('dev').gr_gid)
    except (KeyError, OSError):
        pass


def serve(path=SOCKET_PATH, service=None, uids=None):
    service = service or GameMode()
    uids = allowed_uids() if uids is None else set(uids)
    directory = os.path.dirname(path)
    if directory:
        fix_runtime_dir(directory)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX)
    old = os.umask(0o117)
    try:
        srv.bind(path)
    finally:
        os.umask(old)
    os.chmod(path, 0o660)
    try:
        import grp
        os.chown(path, -1, grp.getgrnam('dev').gr_gid)
    except (KeyError, OSError):
        pass
    srv.listen(4)
    srv.settimeout(WATCH_INTERVAL_S)
    _log('toggle em %s (desligado ate start)' % path)
    while True:
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            service.refresh()   # trava termica mesmo sem toque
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
    service = GameMode()

    def _term(_signum, _frame):
        service.shutdown()      # nunca deixa performance preso
        sys.exit(0)

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    serve(service=service)
    return 0


if __name__ == '__main__':
    sys.exit(main())

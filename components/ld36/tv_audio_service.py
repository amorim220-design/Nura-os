#!/usr/bin/env python3
"""Servico persistente "TV + som": audio Bluetooth do espelhamento.

Reaproveita o caminho provado em laboratorio (15/12/2026): PulseAudio
isolado com null-sink `tv` -> parec em tv.monitor -> PCM ALSA `mira`
-> BlueALSA A2DP/SBC -> receptor. O rele e audio_reconnect.py, sem
mudanca de protocolo; este servico so prepara o ambiente que antes
vivia em RAM e sumia no reboot:

  - config do receptor em /etc/nura/tv-audio.conf (MAC + nome, sem
    segredo; exemplo em packaging/tv-audio.conf.exemplo);
  - runtime em /run/nura/tv-audio (app/client do rele, sessao de
    reconexao, asound.conf gerado com o PCM mira);
  - PulseAudio isolado como dev, socket privado que o Chromium usa
    via PULSE_SERVER (desktop.py);
  - arquivo `live` do video alimentado pelo estado real do servico
    LD36 (/run/nura/ld36-live.sock), para o rele so tocar com video
    ativo -- nunca "live" inventado.

Log proprio em /run/nura/tv-audio.log (nura_log; o journal do
aparelho nao sobe). Sem config do receptor ou sem os pacotes (pulseaudio, bluez,
bluez-alsa, alsa-utils), o servico sobe, registra o motivo e o
socket de audio responde blocked/error: o cartao mostra o estado
real em vez de fingir. Primeiro pareamento continua exigindo
allow_first_pair=1 explicito na config.

Motivo exato (CANDW 19/12/2026: bluetoothd ausente e unidades
bluetooth/bluealsa not-found, mas o cartao so sabia dizer generico):
blocked sem-pacote (binario assumido ausente), sem-daemon-bluetooth
/ sem-daemon-bluealsa (pacote presente, unidade nao encontrada ou
daemon fora do ar) ou sem-receptor (falta so a config). A ordem e a
da cadeia: pacote -> daemon -> receptor; todas as faltas vao ao log.
"""
import os
import pwd
import re
import shutil
import signal
import struct
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import audio_reconnect  # noqa: E402

try:
    import nura_log
except ImportError:  # repo sem instalar: helper vive em v9/src
    for _cand in ("/usr/share/nura/src",
                  os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "..", "device", "nx591j", "v9", "src")):
        if os.path.isfile(os.path.join(_cand, "nura_log.py")):
            sys.path.insert(0, _cand)
            break
    import nura_log


def _log(line):
    nura_log.write_log('tv-audio', line)

CONFIG_PATH = os.environ.get('NURA_TV_AUDIO_CONF', '/etc/nura/tv-audio.conf')
RUNTIME = Path(os.environ.get('NURA_TV_AUDIO_RUNTIME', '/run/nura/tv-audio'))
VIDEO_SOCKET = os.environ.get('LD36_VIDEO_SOCKET', '/run/nura/ld36-live.sock')
AUDIO_SOCKET = RUNTIME / 'app' / 'toggle'
MAC_RE = re.compile(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}')
# Binarios que o caminho assume, com o pacote Alpine de cada um.
# bluetoothd mora em /usr/lib/bluetooth no bluez do Alpine
# (conferido em Alpine edge 19/12/2026; libexec fica por builds).
TOOLS = {
    'bluetoothd': 'bluez',
    'bluetoothctl': 'bluez',
    'bluealsad': 'bluez-alsa',
    'pulseaudio': 'pulseaudio',
    'parec': 'pulseaudio-utils',
    'busctl': 'systemd',
}
TOOL_PATH = ('/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/bluetooth:'
             '/usr/libexec/bluetooth')


def find_tool(name, which=shutil.which):
    return which(name, path=TOOL_PATH)


def missing_tools(which=shutil.which):
    """Binarios assumidos ausentes (nome, pacote), na ordem da cadeia."""
    return [(name, pkg) for name, pkg in TOOLS.items()
            if not find_tool(name, which)]


def unit_state(unit, runner=None, which=shutil.which):
    """'active' | 'inactive' | 'not-found' | 'unknown' (sem systemd).

    CANDW: bluetooth.service/bluealsa.service existiam no pacote mas
    fora do UnitPath do aparelho -> not-found, nao "desligado".
    Sem systemctl (OpenRC) nao bloqueia: quem decide e o rele.
    """
    exe = which('systemctl', path=TOOL_PATH)
    if not exe:
        return 'unknown'
    runner = runner or subprocess.run
    try:
        cat = runner([exe, 'cat', unit], timeout=3,
                     capture_output=True, text=True)
        if cat.returncode != 0:
            return 'not-found'
        state = runner([exe, 'is-active', unit], timeout=3,
                       capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    return 'active' if state.stdout.strip() == 'active' else 'inactive'


def blocked_reason(cfg, which=shutil.which, state_fn=unit_state):
    """(motivo|None, faltas): primeira falta da cadeia pacote ->
    daemon -> receptor, com todas as faltas para o log."""
    faltas = []
    missing = missing_tools(which)
    for name, pkg in missing:
        faltas.append('%s ausente (pacote %s)' % (name, pkg))
    if missing:
        return 'sem-pacote', faltas
    for unit, motivo in (('bluetooth.service', 'sem-daemon-bluetooth'),
                         ('bluealsa.service', 'sem-daemon-bluealsa')):
        state = state_fn(unit)
        if state in ('not-found', 'inactive'):
            faltas.append('%s %s' % (unit, state))
            return motivo, faltas
    if cfg is None:
        faltas.append('sem receptor em %s' % CONFIG_PATH)
        return 'sem-receptor', faltas
    return None, faltas


def parse_config(text):
    """key=value simples; receptor invalido = config invalida."""
    cfg = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        cfg[key.strip()] = value.strip()
    address = cfg.get('receiver_address', '').upper()
    name = cfg.get('receiver_name', '')
    if not MAC_RE.fullmatch(address) or not name:
        return None
    return {
        'receiver_address': address,
        'receiver_name': name,
        'allow_first_pair': cfg.get('allow_first_pair') == '1',
    }


def load_config(path=CONFIG_PATH):
    try:
        return parse_config(Path(path).read_text(encoding='utf-8'))
    except OSError:
        return None


def alsa_config(address):
    return (
        'pcm.mira {\n'
        '    type bluealsa\n'
        '    device "%s"\n'
        '    profile "a2dp"\n'
        '}\n'
        'ctl.mira {\n'
        '    type bluealsa\n'
        '}\n' % address)


def pulse_config(socket_path):
    return (
        'load-module module-native-protocol-unix socket=%s auth-anonymous=0\n'
        'load-module module-null-sink sink_name=tv '
        'sink_properties=device.description=NurArmTV rate=48000 channels=2\n'
        'set-default-sink tv\n' % socket_path)


def _link(target, link):
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        if link.is_symlink() and os.readlink(link) == str(target):
            return
        link.unlink()
    except FileNotFoundError:
        pass
    link.symlink_to(target)


def prepare(runtime, cfg, dev_uid, dev_gid, which=shutil.which):
    """Monta o runtime do rele; devolve lista de problemas (honesto)."""
    problems = []
    app = runtime / 'app'
    client = app / 'client'
    session = runtime / 'session'
    video = runtime / 'video'
    for d in (client, session, video):
        d.mkdir(parents=True, exist_ok=True)
    # O rele confere o dono de app/client (peercred do desktop).
    for d in (runtime, app, client):
        try:
            os.chown(d, dev_uid, dev_gid)
        except (PermissionError, OSError):
            pass
    os.chmod(client, 0o700)
    (session / 'target').write_text(cfg['receiver_address'] + '\n')
    (session / 'receiver-name').write_text(cfg['receiver_name'] + '\n')
    (runtime / 'asound.conf').write_text(alsa_config(cfg['receiver_address']))
    (runtime / 'pulse.pa').write_text(pulse_config(client / 'socket'))
    for tool, link in (
            ('parec', app / 'usr/bin/parec'),
            ('bluetoothctl', session / 'tree/usr/bin/bluetoothctl')):
        found = find_tool(tool, which)
        if found:
            _link(found, link)
        else:
            problems.append(tool + ' ausente (instale pulseaudio/bluez)')
    # bluetoothd incluido (CANDW: era o ausente e ninguem conferia).
    for tool in ('pulseaudio', 'bluealsad', 'busctl', 'bluetoothd'):
        if not find_tool(tool, which):
            problems.append('%s ausente (pacote %s nao instalado)'
                            % (tool, TOOLS[tool]))
    return problems


def video_state(path=VIDEO_SOCKET):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(0.3)
            s.connect(path)
            s.sendall(b'status')
            parts = s.recv(256).decode('ascii', 'replace').split()
            return parts[0] if parts else 'offline'
    except OSError:
        return 'offline'


def feed_video_live(video_dir, stop_event, state_fn=video_state):
    """`live` fresco so com video live de verdade no servico LD36."""
    live = Path(video_dir) / 'live'
    while not stop_event.is_set():
        if state_fn() == 'live':
            try:
                live.write_text(repr(time.monotonic()))
            except OSError:
                pass
        else:
            try:
                live.unlink()
            except OSError:
                pass
        stop_event.wait(1.0)


def start_pulse(runtime, dev_uid, dev_gid):
    client = runtime / 'app' / 'client'
    env = dict(HOME=str(client), XDG_RUNTIME_DIR=str(client),
               PATH='/usr/bin:/bin', LANG='C.UTF-8')
    return subprocess.Popen(
        ['/usr/bin/pulseaudio', '--daemonize=no', '--exit-idle-time=-1',
         '--disallow-exit', '-n', '-F', str(runtime / 'pulse.pa')],
        env=env, user=dev_uid, group=dev_gid, extra_groups=[],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)


def serve_blocked(runtime=RUNTIME, reason='sem-receptor',
                  allowed_uids=None, deadline=None):
    """Socket honesto sem receptor: responde "blocked <motivo>".

    CANDV 19/12/2026: sem config, o servico ficava em signal.pause()
    sem socket e o cartao dizia "nao responde", escondendo o motivo
    real. Mesmo padrao de peercred do ld36_service: so dev e root,
    tres palavras fixas, nenhuma vira shell/caminho/argumento.
    Com deadline (segundos), retorna ao fim do prazo para o main
    reavaliar a falta: daemon que volta ou receptor configurado
    depois nao pode deixar o servico blocked para sempre.
    """
    runtime = Path(runtime)
    app = runtime / 'app'
    app.mkdir(parents=True, exist_ok=True)
    path = app / 'toggle'
    if allowed_uids is None:
        allowed_uids = {0}
        try:
            allowed_uids.add(pwd.getpwnam(
                os.environ.get('LD36_DESKTOP_USER', 'dev')).pw_uid)
        except KeyError:
            pass
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX)
    old = os.umask(0o117)
    try:
        srv.bind(str(path))
    finally:
        os.umask(old)
    try:
        os.chown(path, 0, pwd.getpwnam('dev').pw_gid)
    except (KeyError, PermissionError, OSError):
        pass
    os.chmod(path, 0o660)
    srv.listen(4)
    if deadline is not None:
        srv.settimeout(max(0.1, deadline))
    reply = ('blocked ' + reason).encode('ascii')
    while True:
        try:
            conn, _ = srv.accept()
        except (socket.timeout, TimeoutError):
            srv.close()
            return
        with conn:
            try:
                cred = conn.getsockopt(socket.SOL_SOCKET,
                                       socket.SO_PEERCRED,
                                       struct.calcsize('3i'))
                _pid, uid, _gid = struct.unpack('3i', cred)
                if uid not in allowed_uids:
                    continue
                conn.settimeout(2)
                cmd = conn.recv(32).decode('ascii').strip()
                if cmd not in ('status', 'start', 'stop'):
                    continue
                conn.sendall(reply)
            except (OSError, UnicodeError):
                continue


def main():
    # Motivo exato antes de subir rele que nao pode tocar: sem
    # pacote/daemon o rele so responderia erro generico (CANDW).
    # Reavalia a cada 30 s: fica vivo para o systemd nao reiniciar
    # em loop, com socket respondendo o motivo real ao cartao, e
    # sobe o rele sozinho quando a falta some.
    while True:
        cfg = load_config()
        reason, faltas = blocked_reason(cfg)
        if reason is None:
            break
        for falta in faltas:
            _log('falta: ' + falta)
        _log('som indisponivel (%s); espelhamento de video segue '
             'normal; reavaliando em 30 s' % reason)
        serve_blocked(reason=reason, deadline=30.0)
    dev = pwd.getpwnam(os.environ.get('LD36_DESKTOP_USER', 'dev'))
    problems = prepare(RUNTIME, cfg, dev.pw_uid, dev.pw_gid)
    for p in problems:
        _log('AVISO ' + p)
    os.environ['LD36_SESSION_DIR'] = str(RUNTIME / 'session')
    os.environ['ALSA_CONFIG_PATH'] = str(RUNTIME / 'asound.conf')
    os.environ.setdefault('DBUS_SYSTEM_BUS_ADDRESS',
                          'unix:path=/run/dbus/system_bus_socket')
    if cfg['allow_first_pair']:
        os.environ['LD36_ALLOW_FIRST_PAIR'] = '1'
    pulse = None
    if not any('pulseaudio ausente' in p for p in problems):
        try:
            pulse = start_pulse(RUNTIME, dev.pw_uid, dev.pw_gid)
        except OSError as exc:
            _log('pulseaudio nao subiu: %s' % exc)
    stop_event = threading.Event()
    feeder = threading.Thread(
        target=feed_video_live, args=(RUNTIME / 'video', stop_event),
        daemon=True)
    feeder.start()
    _log('rele em %s receptor %s' % (AUDIO_SOCKET,
                                     cfg['receiver_name']))
    try:
        audio_reconnect.serve(RUNTIME / 'app', RUNTIME / 'video')
    finally:
        stop_event.set()
        if pulse is not None and pulse.poll() is None:
            pulse.terminate()
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Explicit video plus browser audio control for the LD36 preview."""
import os
import socket
import sys
import threading
import time

LABELS = {
    'idle': ('TV + som', 'Iniciar'),
    'audio': ('Som do Chromium', 'Iniciar'),
    'starting': ('Conectando', 'Parar'),
    'live': ('Som ativo', 'Parar'),
    'both': ('TV + som', 'Parar'),
    'stopping': ('Encerrando', ''),
    'blocked': ('Inicie a TV', ''),
    'error': ('Verificar áudio', 'Tentar'),
    'offline': ('Som indisponível', ''),
}


def _read_label(sock, deadline_s=0.3):
    """Read one state label with framing (M18).

    A single recv(32) assumed the reply arrives whole; accumulate
    until a known label is complete, the bytes stop being a prefix
    of one, EOF, or the deadline passes.
    """
    buf = b''
    end = time.monotonic() + deadline_s
    while True:
        try:
            text = buf.decode('ascii')
        except UnicodeError:
            return 'offline'
        if text in LABELS:
            return text
        # "error <detalhe>" / "blocked sem-receptor": primeira
        # palavra completa ja decide o estado.
        head, sep, _detail = text.partition(' ')
        if sep and head in LABELS:
            return head
        if buf and not any(label.startswith(text) for label in LABELS):
            return 'offline'
        remaining = end - time.monotonic()
        if remaining <= 0 or len(buf) >= 256:
            return 'offline'
        try:
            sock.settimeout(remaining)
            chunk = sock.recv(256 - len(buf))
        except OSError:
            return 'offline'
        if not chunk:
            return 'offline'
        buf += chunk


def send(path, cmd):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(0.15)
            s.connect(path)
            s.sendall(cmd.encode('ascii'))
            return _read_label(s)
    except (OSError, UnicodeError):
        return 'offline'


class Combined:
    """Video+audio ownership state machine.

    'status' is pure: it never starts anything (M18). The floating
    button polls with 'tick', which is the only poll allowed to
    auto-start audio once owned video is live. Ownership flags are
    only cleared after the owning service confirms the stop, so a
    failed/offline stop can be retried instead of losing the video.
    """

    def __init__(self, video, sound):
        self.video, self.sound = video, sound
        self.until = 0
        self.owns_video = False
        self.owns_audio = False

    def _stop(self, v, a):
        self.until = 0
        # Audio first, but its failure never blocks stopping video.
        sound_result = self.sound('stop')
        audio_ok = (sound_result in ('idle', 'stopping')
                    or a in ('idle', 'blocked'))
        if self.owns_video:
            if v in ('live', 'starting', 'offline'):
                if self.video('stop') in ('stopping', 'idle'):
                    self.owns_video = False
                # else: unconfirmed, keep ownership for a retry
            else:  # idle/error: video already stopped or failed
                self.owns_video = False
        if self.owns_video or not audio_ok:
            self.owns_audio = not audio_ok
            return 'error'
        self.owns_audio = False
        return 'stopping'

    def request(self, cmd='status'):
        v = self.video('status')
        a = self.sound('status')
        if cmd == 'stop':
            return self._stop(v, a)
        if v not in ('starting', 'live'):
            if v in ('idle', 'error'):
                self.owns_video = False
                self.until = 0
                if a != 'offline':
                    if cmd == 'start' and self.video('start') == 'starting':
                        self.until = time.monotonic() + 30
                        self.owns_video = True
                        return 'starting'
                    return 'idle'
            # v offline: transient, keep ownership/until for recovery
            return 'offline'
        if self.until and time.monotonic() >= self.until:
            self.until = 0
        if v == 'starting' or a == 'blocked':
            return 'starting' if self.owns_video else 'blocked'
        if a == 'offline':
            self.until = 0
            return 'offline'
        if (cmd == 'sound' or (cmd == 'tick' and self.until)) \
                and a in ('idle', 'error'):
            self.until = 0
            a = self.sound('start')
            if a in ('starting', 'live'):
                self.owns_audio = True
        if a == 'idle':
            self.owns_audio = False
            return 'audio'
        if a == 'live' and self.owns_video:
            return 'both'
        return a


def action_for(state):
    if state == 'both':
        return 'stop'
    if state in ('audio', 'error'):
        # 'error' here is an audio error with video live: retry sound.
        # (The old ('idle', 'error') start branch was unreachable.)
        return 'sound'
    if state in ('starting', 'live'):
        return 'stop'
    if state == 'idle':
        return 'start'
    return 'status'


class Poller:
    """Socket polling off the X11 thread (M18).

    Sequential video+audio polls could block painting/input for the
    sum of both socket timeouts; the worker owns request() calls,
    the UI thread only reads .state and queues button actions.
    """

    def __init__(self, request, interval=0.45):
        self._request = request
        self.interval = interval
        self.state = 'offline'
        self._pending = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    def action(self, cmd):
        with self._lock:
            self._pending = cmd

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                cmd, self._pending = self._pending, None
            try:
                state = self._request(cmd or 'tick')
            except Exception:
                state = 'offline'
            with self._lock:
                self.state = state
            self._stop.wait(self.interval)

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)



DEFAULT_VIDEO_SOCKET = '/run/nura/ld36-live.sock'


def floating(video_path=DEFAULT_VIDEO_SOCKET, audio_path=None, display=':0'):
    if audio_path is None:
        audio_path = sys.argv[1]
    request = Combined(lambda cmd: send(video_path, cmd),
                       lambda cmd: send(audio_path, cmd)).request
    poller = Poller(request).start()
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from x11_button import floating_button
    floating_button(
        labels=LABELS, get_state=lambda: poller.state,
        action_for=action_for, on_action=poller.action,
        title_for=lambda state, title: title,
        subtitle_for=lambda state: 'Tela inteira + todas as abas'
        if state in ('idle', 'both') else
        ('Todas as abas' if state != 'error' else 'Tente de novo'),
        x=1615, y=188, display=display,
        active_states=('live', 'starting', 'both'), poll_interval=0.1)


if __name__ == '__main__':
    floating()

"""No device, network, display or capture needed."""
import ctypes
import io
import os
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from queue import Queue
from unittest.mock import patch, Mock
from screen_adaptive import Cadence, FrameGate, fingerprint, star_caps
from tv_combined import Combined, Poller, action_for
import audio_reconnect as audio
import bars_trial
import screen_adaptive
import screen_source
import tv_combined
import usb_write
import screen_link
import trial_ep0
import auth as ld36_auth
import receiver_auth
from mirror import Mirror, ProtocolError


class CombinedTest(unittest.TestCase):
    def setUp(self):
        self.v, self.a = 'idle', 'blocked'
        self.log = []
        def video(cmd):
            if cmd != 'status':
                self.log.append('video '+cmd)
                self.v = 'starting' if cmd=='start' else 'stopping'
            return self.v
        def sound(cmd):
            if cmd != 'status':
                self.log.append('sound '+cmd)
                self.a = 'starting' if cmd=='start' else 'idle'
            return self.a
        self.ui = Combined(video,sound)

    def test_video_then_audio(self):
        self.assertEqual(self.ui.request('start'),'starting')
        self.assertEqual(self.ui.request('tick'),'starting')
        self.v,self.a = 'live','idle'
        self.assertEqual(self.ui.request('tick'),'starting')
        self.a = 'live'
        self.assertEqual(self.ui.request('tick'),'both')
        self.ui.request('stop')
        self.assertEqual(self.log,['video start','sound start','sound stop','video stop'])

    def test_video_only(self):
        self.v,self.a='live','idle'
        self.assertEqual(self.ui.request(),'audio')
        self.assertFalse(self.log)
        self.ui.request('sound')
        self.ui.request('stop')
        self.assertEqual(self.log,['sound start','sound stop'])

    def test_cancel_pending(self):
        self.ui.request('start')
        self.ui.request('stop')
        self.v,self.a='live','idle'
        self.ui.request()
        self.assertNotIn('sound start',self.log)

    def test_expired_or_lost(self):
        self.ui.request('start')
        self.ui.until=1
        self.v,self.a='live','idle'
        self.ui.request()
        self.assertNotIn('sound start',self.log)
        self.a='offline'
        self.assertEqual(self.ui.request('sound'),'offline')

    def test_cadence(self):
        c=Cadence()
        for sample,fps in [((0,0),6),((100,5),6),((200,11),4),((300,26),4),
                           ((400,60),4),((500,100),4),((600,145),6)]:
            c.update(sample)
            self.assertEqual(c.fps,fps)

    @patch('audio_reconnect.run')
    @patch('audio_reconnect.Path.read_text',return_value='unknown')
    def test_invalid_receiver(self,read,cmd):
        self.assertFalse(audio.connect())
        cmd.assert_not_called()

    @patch.dict('os.environ',{'ALSA_CONFIG_PATH':'mock','DBUS_SYSTEM_BUS_ADDRESS':'mock'})
    @patch('audio_reconnect.run',return_value='')
    @patch('audio_reconnect.Path.read_text',return_value=':'.join(['AA']*6))
    def test_missing_receiver(self,read,cmd):
        self.assertFalse(audio.connect())
        for call in cmd.call_args_list:
            self.assertNotIn('pair',call.args)
            self.assertNotIn('connect',call.args)


class RobustnessTest(unittest.TestCase):
    def test_ep0_exact_read_short_and_deadline(self):
        r, w = os.pipe()
        os.set_blocking(r, False)
        os.write(w, b'ab')
        with self.assertRaises((IOError, TimeoutError)):
            trial_ep0._read_exact(r, 4, time.monotonic() + 0.2)
        os.close(w)
        with self.assertRaises(IOError):
            trial_ep0._read_exact(r, 4, time.monotonic() + 1)
        os.close(r)

    def test_ep0_exact_write_deadline(self):
        r, w = os.pipe()
        os.set_blocking(w, False)
        # Fill the pipe so the next write cannot progress.
        try:
            while True:
                os.write(w, b'x' * 65536)
        except BlockingIOError:
            pass
        with self.assertRaises(TimeoutError):
            trial_ep0._write_exact(w, b'y', time.monotonic() + 0.2)
        os.close(r); os.close(w)

    def test_ep0_write_nao_espera_writable_do_poll(self):
        # FunctionFS ep0 aceita descritores antes do bind sem sinalizar
        # POLLOUT: select nunca marca writable, mas write aceita.
        r, w = os.pipe()
        os.set_blocking(w, False)
        with patch.object(trial_ep0.select, 'select',
                               return_value=([], [], [])):
            n = trial_ep0._write_exact(w, b'descritores',
                                       time.monotonic() + 1)
        self.assertEqual(n, 11)
        self.assertEqual(os.read(r, 11), b'descritores')
        os.close(r); os.close(w)

    def test_streaming_continuo_desarma_alarme_do_handshake(self):
        # Fisico 17/12/2026: imagem na TV por segundos e bulk deadline
        # do alarme de handshake (4 s) matando streaming saudavel.
        # Continuo desarma; limitado arma o teto proprio de 46 s.
        session = Mock()
        session.session.mode.width = 1280
        session.session.mode.height = 720
        account = Mock(pw_uid=10000, pw_gid=10000, pw_dir='/home/dev')
        old = signal.signal(signal.SIGALRM,
                            lambda *_: (_ for _ in ()).throw(
                                TimeoutError('bulk deadline')))
        try:
            with patch.object(screen_link.pwd, 'getpwuid',
                              return_value=account), \
                 patch.dict(os.environ, {'LD36_DESKTOP_UID': '10000',
                                         'LD36_CONTINUOUS': '1',
                                         'LD36_DISPLAY': 'invalido'}):
                signal.setitimer(signal.ITIMER_REAL, 0.2)
                with self.assertRaises(ValueError):
                    screen_link.send(session, 1, 2)
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)
                time.sleep(0.3)  # alarme herdado nao dispara
            with patch.object(screen_link.pwd, 'getpwuid',
                              return_value=account), \
                 patch.dict(os.environ, {'LD36_DESKTOP_UID': '10000',
                                         'LD36_DISPLAY': 'invalido'}):
                os.environ.pop('LD36_CONTINUOUS', None)
                with self.assertRaises(ValueError):
                    screen_link.send(session, 1, 2)
                self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0], 40)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)

    def test_capture_env_carrega_cookie_do_xorg(self):
        # CANDW 19/12/2026: captura sem XAUTHORITY recusada pelo
        # Xorg autenticado apos handshake completo.
        account = Mock(pw_dir='/home/dev')
        mode = Mock(fps=55, bitrate=30000000)
        with patch.dict(os.environ, {}, clear=True):
            env = screen_link.capture_env(account, ':0', mode)
        self.assertEqual(env['XAUTHORITY'], '/run/nura/xauthority')
        self.assertEqual(env['DISPLAY'], ':0')
        with patch.dict(os.environ, {'XAUTHORITY': '/tmp/cookie'}):
            env = screen_link.capture_env(account, ':0', mode)
        self.assertEqual(env['XAUTHORITY'], '/tmp/cookie')

    def test_heartbeats_fragmented_coalesced_and_many(self):
        r, w = os.pipe()
        pending = Queue(512)
        t = threading.Thread(target=screen_link.heartbeats, args=(r, pending), daemon=True)
        t.start()
        os.write(w, b'\0\0')          # fragmented PING
        os.write(w, b'\0\0')
        os.write(w, bytes(8))           # coalesced PINGs
        for _ in range(200):            # beyond the old 128-read limit
            os.write(w, bytes(4))
        os.close(w)
        t.join(5)
        self.assertFalse(t.is_alive())
        got = b''
        while not pending.empty():
            got += pending.get_nowait()
        self.assertEqual(got, bytes(4 * 203))

    def test_heartbeats_full_queue_coalesces_pings(self):
        r, w = os.pipe()
        pending = Queue(1)
        pending.put_nowait(bytes(4))
        t = threading.Thread(target=screen_link.heartbeats, args=(r, pending), daemon=True)
        t.start()
        for _ in range(20):
            os.write(w, bytes(4))
        os.close(w)
        t.join(5)
        self.assertFalse(t.is_alive())  # did not die on Full

    def test_restore_cleanup_idempotent_and_complete(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            g, cfg, fn, mount = root/'g', root/'g/cfg', root/'g/fn', root/'ffs'
            link = cfg/'ffs.ld36trial'
            base, udc = root/'base', root/'udc'
            for d in (g, cfg, fn, mount):
                d.mkdir(parents=True, exist_ok=True)
            link.symlink_to(fn)
            base.write_text('')
            udc.write_text(trial_ep0.controller)
            with patch.multiple(trial_ep0, g=g, cfg=cfg, fn=fn, mount=mount,
                                link=link, base=base, udc=udc):
                trial_ep0.restore()
                trial_ep0.restore()  # idempotent
            self.assertEqual(base.read_text().strip(), trial_ep0.controller)
            # g itself stays only because the fake fs keeps idVendor/
            # idProduct as real files; configfs attributes do not block.
            self.assertFalse(cfg.exists())
            self.assertFalse(fn.exists())
            self.assertFalse(mount.exists())

    def test_cleanup_continues_after_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            g, cfg, fn, mount = root/'g', root/'g/cfg', root/'g/fn', root/'ffs'
            link = cfg/'ffs.ld36trial'
            for d in (g, cfg, fn, mount):
                d.mkdir(parents=True, exist_ok=True)
            (fn/'stuck').write_text('x')  # rmdir(fn) fails
            link.symlink_to(fn)
            with patch.multiple(trial_ep0, g=g, cfg=cfg, fn=fn, mount=mount, link=link):
                with self.assertRaises(Exception):
                    trial_ep0.cleanup()
            self.assertFalse(link.is_symlink())   # earlier steps still ran
            self.assertFalse(mount.exists())      # later steps still ran

    def test_audio_stop_never_raises(self):
        p = Mock()
        p.poll.return_value = None
        p.wait.side_effect = [subprocess.TimeoutExpired('x', 2), 0]
        self.assertEqual(audio.stop([p]), ())
        self.assertGreaterEqual(p.kill.call_count, 1)

    def test_stale_socket_removal(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'toggle'
            path.write_text('alien')
            with self.assertRaises(Exception):
                audio._remove_stale_socket(path)
            self.assertTrue(path.exists())  # never delete a regular file
            path.unlink()
            s = socket.socket(socket.AF_UNIX)
            s.bind(str(path)); s.close()    # dead socket left behind
            audio._remove_stale_socket(path)
            self.assertFalse(path.exists())
            live = socket.socket(socket.AF_UNIX)
            live.bind(str(path)); live.listen(1)
            try:
                with self.assertRaises(Exception):
                    audio._remove_stale_socket(path)
                self.assertTrue(path.exists())
            finally:
                live.close()

    def _fake_lib(self, writei_results):
        lib = Mock()
        lib.snd_pcm_open.return_value = 0
        lib.snd_pcm_set_params.return_value = 0
        lib.snd_pcm_format_value.return_value = 2
        lib.snd_pcm_writei.side_effect = writei_results
        lib.snd_pcm_recover.return_value = 0
        return lib

    def test_audio_live_only_after_pcm_and_recover(self):
        with tempfile.TemporaryDirectory() as td:
            live = Path(td)/'live'
            lib = self._fake_lib([-32, 960])  # xrun, recover, then write
            stdin = Mock()
            stdin.buffer = io.BytesIO(bytes(3840))
            with patch.object(audio.C, 'CDLL', return_value=lib), \
                 patch.object(audio.sys, 'stdin', stdin):
                audio.stream(live)
            lib.snd_pcm_recover.assert_called()
            self.assertTrue(live.exists())

    def test_audio_recover_bounded_and_no_live(self):
        with tempfile.TemporaryDirectory() as td:
            live = Path(td)/'live'
            lib = self._fake_lib([-32] * 100)
            stdin = Mock()
            stdin.buffer = io.BytesIO(bytes(3840))
            with patch.object(audio.C, 'CDLL', return_value=lib), \
                 patch.object(audio.sys, 'stdin', stdin):
                with self.assertRaises(RuntimeError):
                    audio.stream(live)
            self.assertLessEqual(lib.snd_pcm_recover.call_count, 10)
            self.assertFalse(live.exists())

    def test_live_freshness(self):
        with tempfile.TemporaryDirectory() as td:
            live = Path(td)/'live'
            now = time.monotonic()
            self.assertFalse(audio._live_fresh(live, now - 10, now))
            live.write_text(str(now - 10))       # stale stamp
            self.assertFalse(audio._live_fresh(live, now - 20, now))
            live.write_text(str(now))            # fresh but before relay start
            self.assertFalse(audio._live_fresh(live, now + 1, now))
            self.assertTrue(audio._live_fresh(live, now - 1, now))

    def test_handshake_fragmented_and_coalesced(self):
        fed, answered = [], []
        inner = Mock(); inner.phase = 'ack'
        inner._sync_control.return_value = bytes(32)
        session = Mock(); session.session = inner
        session.feed.side_effect = fed.append
        hs = trial_ep0._Handshake(session)
        peer = bytearray(32)
        peer[:8] = b'\x20\0\0\0_PPA'
        peer[16:22] = bytes.fromhex('0c000000 0a01')
        chunk = bytes(peer) + bytes(4)          # coalesced _PPA + PING
        hs.feed(chunk[:10], answered.append)    # fragmented across reads
        hs.feed(chunk[10:], answered.append)
        self.assertEqual(len(answered), 1)      # peer sync answered once
        self.assertEqual(answered[0][21], 0x81)
        self.assertEqual(fed, [bytes(4)])       # PING still delivered

    def test_handshake_early_star_and_sync_v3(self):
        fed = []
        inner = Mock(); inner.phase = 'sync'
        session = Mock(); session.session = inner
        def feed(packet):
            fed.append(packet)
            if inner.phase == 'sync':
                inner.phase = 'ack'
            elif packet[4:8] == b'_PPA':
                inner.phase = 'star'
        session.feed.side_effect = feed
        hs = trial_ep0._Handshake(session)
        sync = bytearray(25)
        sync[:8] = b'\x19\0\0\0CNYS'
        sync[16:18] = (3).to_bytes(2, 'little')
        hs.feed(bytes(sync[:7]), lambda r: None)
        hs.feed(bytes(sync[7:]), lambda r: None)
        self.assertEqual(int.from_bytes(fed[0][16:18], 'little'), 2)  # v3->v2
        star = bytearray(32)
        star[:8] = b'\x20\0\0\0RRIM'; star[16:20] = b'RATS'
        hs.feed(bytes(star), lambda r: None)    # STAR before ACK: held
        self.assertEqual(len(fed), 1)
        ack = bytearray(32); ack[:8] = b'\x20\0\0\0_PPA'
        hs.feed(bytes(ack), lambda r: None)
        self.assertEqual(fed[1], bytes(ack))
        self.assertEqual(fed[2], bytes(star))   # released after ACK

    def test_build_failure_closes_fd_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            g, cfg, fn, mount = root/'g', root/'g/cfg', root/'g/fn', root/'ffs'
            link = cfg/'ffs.ld36trial'
            base = root/'base'; base.mkdir()
            (base/'idVendor').write_text('0x1'); (base/'idProduct').write_text('0x2')
            r, w = os.pipe()
            with patch.multiple(trial_ep0, g=g, cfg=cfg, fn=fn, mount=mount,
                                link=link, base=base/'UDC'), \
                 patch.object(trial_ep0.subprocess, 'run', return_value=Mock()), \
                 patch.object(trial_ep0.os, 'open', return_value=r), \
                 patch.object(trial_ep0, 'descriptors', side_effect=IOError('boom')):
                with self.assertRaises(IOError):
                    trial_ep0.build()
            with self.assertRaises(OSError):
                os.fstat(r)                     # EP0 fd was closed
            os.close(w)
            # g itself stays only because the fake fs keeps idVendor/
            # idProduct as real files; configfs attributes do not block.
            self.assertFalse(cfg.exists())
            self.assertFalse(fn.exists())
            self.assertFalse(mount.exists())

    def test_live_no_timer_still_binds_and_negotiates(self):
        # Regressao 17/12/2026: o servico persistente define
        # LD36_NO_TIMER=1 e o bind do UDC nunca acontecia, entao a
        # TV nao espelhava. So o timer externo e condicional.
        order = []
        base, udc = Mock(), Mock()
        base.write_text.side_effect = lambda v: order.append(('base', v))
        udc.write_text.side_effect = lambda v: order.append(('udc', v))
        g, mount = Mock(), Mock()
        g.exists.return_value = mount.exists.return_value = False
        with patch.dict(os.environ, {'LD36_NO_TIMER': '1'}), \
             patch.multiple(trial_ep0, base=base, udc=udc, g=g, mount=mount), \
             patch.object(trial_ep0, 'bound',
                          return_value=trial_ep0.controller), \
             patch.object(trial_ep0, 'build', return_value=123), \
             patch.object(trial_ep0, 'negotiate',
                          side_effect=lambda fd: order.append(('neg', fd))), \
             patch.object(trial_ep0, 'mirror',
                          side_effect=lambda s, fd: order.append(('mir', fd))), \
             patch.object(trial_ep0, '_restore_udc'), \
             patch.object(trial_ep0, 'cleanup'), \
             patch.object(trial_ep0.os, 'close'), \
             patch.object(trial_ep0.subprocess, 'run') as timer_check, \
             patch.object(trial_ep0.time, 'sleep'):
            trial_ep0.run(True)
        timer_check.assert_not_called()
        self.assertEqual(order, [('base', '\n'),
                                 ('udc', trial_ep0.controller),
                                 ('neg', 123), ('mir', 123)])


class PerformanceTest(unittest.TestCase):
    """A10: static-frame skip, thermal steps and STAR caps (simulation)."""

    def test_static_frames_skip_encode_work(self):
        gate = FrameGate(refresh=2.0)
        frame = bytes(range(256)) * 64
        sent = sum(gate.should_send(fingerprint(frame), now=i / 6)
                   for i in range(60))          # 10 s of static screen
        # First frame plus periodic refresh only: most encodes skipped.
        self.assertLessEqual(sent, 6)
        self.assertEqual(gate.skipped, 60 - sent)

    def test_changed_frames_always_send(self):
        gate = FrameGate()
        sent = 0
        for i in range(30):
            frame = bytearray(1920 * 4 * 1080)
            band = slice(i * 36 * 1920 * 4, (i * 36 + 36) * 1920 * 4)
            frame[band] = b'\xff' * (36 * 1920 * 4)  # moving window band
            sent += gate.should_send(
                fingerprint(bytes(frame), stride=1920 * 4), now=i / 6)
        self.assertEqual(sent, 30)
        self.assertEqual(gate.skipped, 0)

    def test_fingerprint_detects_sampled_change(self):
        a = bytearray(1920 * 4 * 1080)
        b = bytearray(a)
        b[(540 * 1920 + 960) * 4] = 255         # centre pixel
        self.assertNotEqual(fingerprint(bytes(a), stride=1920 * 4),
                            fingerprint(bytes(b), stride=1920 * 4))
        self.assertEqual(fingerprint(bytes(a), stride=1920 * 4),
                         fingerprint(bytes(a), stride=1920 * 4))

    def test_cpu_steps_down_to_two_and_recovers(self):
        c = Cadence()
        busy = [(0, 0), (100, 5), (200, 10), (300, 15), (400, 20)]
        for sample in busy:
            c.update(sample)
        self.assertEqual(c.fps, 2)              # 6 -> 4 -> 2 under load
        quiet = [(500, 110), (600, 200), (700, 290), (800, 380),
                 (900, 470), (1000, 560)]
        for sample in quiet:
            c.update(sample)
        self.assertEqual(c.fps, 6)

    def test_thermal_cap_steps_and_hysteresis(self):
        temps = iter([45000, 56000, 61000, 66000, 63000, 52000, 44000])
        c = Cadence(temp_reader=lambda: next(temps))
        caps = []
        for i in range(7):
            c.interval(i * 10)
            caps.append(c.fps)
        self.assertEqual(caps, [6, 4, 2, 1, 1, 4, 6])

    def test_stat_error_keeps_reduced_fps(self):
        c = Cadence(temp_reader=lambda: None)
        for sample in [(0, 0), (100, 5), (200, 10)]:
            c.update(sample)
        self.assertEqual(c.fps, 4)
        with patch('builtins.open', side_effect=OSError):
            c.interval(100)
        self.assertEqual(c.fps, 4)              # not back to 6 on error

    def test_star_caps_never_raise_local_limits(self):
        self.assertEqual(star_caps({}), (6, 6_000_000))
        self.assertEqual(star_caps({'LD36_STAR_FPS': '30',
                                    'LD36_STAR_BITRATE': '8000000'}),
                         (6, 6_000_000))
        self.assertEqual(star_caps({'LD36_STAR_FPS': '4',
                                    'LD36_STAR_BITRATE': '2000000'}),
                         (4, 2_000_000))
        self.assertEqual(star_caps({'LD36_STAR_FPS': 'lixo',
                                    'LD36_STAR_BITRATE': '-1'}),
                         (6, 6_000_000))
        c = Cadence(max_fps=4, temp_reader=lambda: 30000)
        self.assertEqual(c.fps, 4)





class MediumLd36Test(unittest.TestCase):
    """M14-M18 regressions; each fails on the pre-fix code."""

    # M14: central USB writer
    def test_usb_write_all_caps_chunks(self):
        r, w = os.pipe()
        data = bytes(range(256)) * 40          # 10240 bytes
        got = []
        def collect():
            while sum(map(len, got)) < len(data):
                chunk = os.read(r, 65536)
                if not chunk:
                    break
                got.append(chunk)
        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        sizes = []
        real_write = os.write
        def recording(fd, chunk):
            sizes.append(len(chunk))
            return real_write(fd, chunk)
        with patch.object(os, 'write', recording):
            self.assertEqual(usb_write.write_all(w, data), len(data))
        reader.join(5)
        os.close(r); os.close(w)
        self.assertTrue(sizes and max(sizes) <= 4096)
        self.assertEqual(b''.join(got), data)

    def test_usb_writer_deadline_and_rx_drain_between(self):
        r, w = os.pipe()
        os.set_blocking(w, False)
        try:
            while True:
                os.write(w, b'x' * 65536)
        except BlockingIOError:
            pass
        drains = []
        write = usb_write.writer(w, deadline=time.monotonic() + 0.25,
                                 between=lambda: drains.append(1))
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            write(b'y' * 8192)
        self.assertLess(time.monotonic() - start, 2)
        self.assertGreaterEqual(len(drains), 2)   # RX drained while blocked
        os.close(r); os.close(w)

    def test_bars_drain_runs_past_128_reads(self):
        left, right = socket.socketpair()
        t = threading.Thread(target=bars_trial.drain,
                             args=(left.detach(),), daemon=True)
        t.start()
        for _ in range(200):                      # old cap was 128 reads
            right.sendall(b'x')                   # raises if drain closed
            time.sleep(0.002)
        right.close()
        t.join(5)
        self.assertFalse(t.is_alive())

    # M15: Bluetooth reconnection
    def test_known_device_name_with_spaces(self):
        rows = 'Device AA:BB:CC:DD:EE:FF Minha TV Sala\n'
        self.assertTrue(audio._known_device(
            rows, 'AA:BB:CC:DD:EE:FF', 'Minha TV Sala'))
        self.assertFalse(audio._known_device(
            rows, 'AA:BB:CC:DD:EE:FF', 'Outra TV'))

    def _connect_env(self, td):
        base = Path(td)
        (base / 'target').write_text('aa:bb:cc:dd:ee:ff')
        (base / 'receiver-name').write_text('Minha TV Sala')
        ctl = base / 'tree/usr/bin/bluetoothctl'
        ctl.parent.mkdir(parents=True)
        ctl.write_text('#!/bin/sh\n'); ctl.chmod(0o755)
        alsa = base / 'alsa.conf'
        alsa.write_text('AA:BB:CC:DD:EE:FF')
        env = {'ALSA_CONFIG_PATH': str(alsa),
               'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/dbus'}
        return base, ctl, env

    def test_connect_absolute_paths_and_spaced_name(self):
        with tempfile.TemporaryDirectory() as td:
            base, ctl, env = self._connect_env(td)
            calls = []
            ready = iter(['', '', 'u 48000'])
            def fake_run(*args, limit=5):
                calls.append(args)
                if args[0].endswith('busctl'):
                    return next(ready)
                if 'devices' in args:
                    return 'Device AA:BB:CC:DD:EE:FF Minha TV Sala'
                if 'info' in args:
                    return 'Paired: yes'
                return ''
            with patch.dict(os.environ, env), \
                 patch.object(audio, '_fixed_which',
                              return_value='/usr/bin/busctl'), \
                 patch.object(audio, 'run', side_effect=fake_run):
                self.assertTrue(audio.connect(base=base))
            ctl_calls = [c for c in calls if c[0] == str(ctl)]
            self.assertTrue(ctl_calls)            # absolute, verified path
            self.assertTrue(all(c[0].startswith('/') for c in calls))

    def test_connect_first_pairing_needs_confirmation(self):
        with tempfile.TemporaryDirectory() as td:
            base, ctl, env = self._connect_env(td)
            def make_run(calls):
                def fake_run(*args, limit=5):
                    calls.append(args)
                    if args[0].endswith('busctl'):
                        return ''
                    if 'devices' in args:
                        return 'Device AA:BB:CC:DD:EE:FF Minha TV Sala'
                    if 'info' in args:
                        return 'Paired: no'
                    return ''
                return fake_run
            for allow, paired in ((False, False), (True, True)):
                calls = []
                with patch.dict(os.environ, env), \
                     patch.object(audio, '_fixed_which',
                                  return_value='/usr/bin/busctl'), \
                     patch.object(audio, 'run', side_effect=make_run(calls)):
                    audio.connect(base=base, allow_pair=allow)
                self.assertEqual(any('pair' in c for c in calls), paired)

    def test_connect_global_deadline(self):
        with tempfile.TemporaryDirectory() as td:
            base, ctl, env = self._connect_env(td)
            with patch.dict(os.environ, env), \
                 patch.object(audio, '_fixed_which',
                              return_value='/usr/bin/busctl'), \
                 patch.object(audio, 'run') as run:
                self.assertFalse(audio.connect(base=base, deadline_s=0))
            run.assert_not_called()

    def test_cancel_link_sigterm_before_sigkill(self):
        p = Mock(); p.pid = 4242
        p.wait.side_effect = [subprocess.TimeoutExpired('x', 1), 0]
        signals = []
        with patch.object(audio.os, 'killpg',
                          side_effect=lambda pid, sig: signals.append(sig)):
            audio.cancel_link(p, grace=0.01)
        self.assertEqual(signals, [signal.SIGTERM, signal.SIGKILL])

    # M16: audio server socket/framing/exceptions
    def test_read_command_fragmented_and_invalid(self):
        left, right = socket.socketpair()
        right.sendall(b'sta')
        threading.Timer(0.05, right.sendall, args=(b'tus',)).start()
        self.assertEqual(audio._read_command(left), b'status')
        right.sendall(b'xyz')
        self.assertEqual(audio._read_command(left), b'')
        right.sendall(b'sto')
        right.close()
        self.assertEqual(audio._read_command(left), b'')
        left.close()

    def test_peer_uid_short_read(self):
        conn = Mock()
        conn.getsockopt.return_value = b'\x01\x02'
        self.assertIsNone(audio._peer_uid(conn))
        conn.getsockopt.return_value = struct.pack('3i', 1, 1000, 1000)
        self.assertEqual(audio._peer_uid(conn), 1000)

    def test_bind_toggle_private_and_umask_restored(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'toggle'
            owner = Mock(st_uid=os.getuid(), st_gid=os.getgid())
            old = os.umask(0o022)
            try:
                with socket.socket(socket.AF_UNIX) as s:
                    audio._bind_toggle(s, path, owner)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(os.umask(0o022), 0o022)  # restored
            finally:
                os.umask(old)

    def test_serve_root_owner_is_real_validation(self):
        owner = Mock(st_uid=0, st_gid=0)
        with patch.object(Path, 'stat', return_value=owner):
            with self.assertRaises(RuntimeError):
                audio.serve(Path('/tmp/app'), Path('/tmp/video'))

    def test_relay_registers_children_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as td:
            app = Path(td)
            (app / 'client').mkdir()
            source = Mock(); source.stdout = Mock()
            with patch.object(audio.sp, 'Popen',
                              side_effect=[source, OSError('no sink')]):
                with self.assertRaises(OSError):
                    audio.relay(app, 1000, 1000)
            source.kill.assert_called_once()
            self.assertNotIn(source, audio._LIVE_CHILDREN)
            sink = Mock()
            with patch.object(audio.sp, 'Popen',
                              side_effect=[source, sink]):
                children = audio.relay(app, 1000, 1000)
            self.assertEqual(children, (source, sink))
            self.assertIn(source, audio._LIVE_CHILDREN)
            self.assertIn(sink, audio._LIVE_CHILDREN)
            source.poll.return_value = sink.poll.return_value = 0
            audio.stop(children)
            self.assertNotIn(source, audio._LIVE_CHILDREN)
            self.assertNotIn(sink, audio._LIVE_CHILDREN)

    # M17: ctypes ALSA/GStreamer/XShm
    def test_alsa_signatures_declared(self):
        lib = Mock()
        audio._alsa_signatures(lib)
        self.assertIs(lib.snd_pcm_writei.restype, ctypes.c_long)
        self.assertIs(lib.snd_pcm_writei.argtypes[1], ctypes.c_void_p)
        self.assertIs(lib.snd_pcm_open.restype, ctypes.c_int)
        self.assertIs(lib.snd_pcm_close.argtypes[0], ctypes.c_void_p)

    def test_alsa_writei_gets_pointer_not_slice(self):
        lib = Mock()
        lib.snd_pcm_open.return_value = 0
        lib.snd_pcm_set_params.return_value = 0
        lib.snd_pcm_format_value.return_value = 2
        lib.snd_pcm_writei.return_value = 960
        stdin = Mock(); stdin.buffer = io.BytesIO(bytes(3840))
        with patch.object(audio.C, 'CDLL', return_value=lib), \
             patch.object(audio.sys, 'stdin', stdin):
            audio.stream(None)
        pointer = lib.snd_pcm_writei.call_args.args[1]
        self.assertIsInstance(pointer, int)

    def test_nal_types_empty_unit_is_framing_error(self):
        for module in (screen_adaptive, screen_source):
            self.assertEqual(
                module.nal_types(b'\0\0\0\1\x67x\0\0\0\1\x68y\0\0\0\1\x65z'),
                [7, 8, 5])
            with self.assertRaises(RuntimeError):   # not IndexError
                module.nal_types(b'\0\0\0\1\x67x\0\0\0\1')
            with self.assertRaises(RuntimeError):
                module.nal_types(b'garbage')

    def test_frame_header_eof_is_ioerror(self):
        with self.assertRaises(IOError):
            screen_link.read_frame_header(io.BytesIO(b'\x05\x00'))
        self.assertEqual(
            screen_link.read_frame_header(io.BytesIO(struct.pack('<I', 42))),
            42)

    def test_shared_capture_close_idempotent_and_partial(self):
        obj = screen_adaptive.SharedCapture.__new__(
            screen_adaptive.SharedCapture)
        obj.im = 123
        obj.seg = screen_adaptive.Segment()
        obj.seg.addr = 456
        obj.detach, obj.unmap, obj.destroy = Mock(), Mock(), Mock()
        obj._shmctl = Mock(return_value=0)
        obj._sid, obj._attached = 7, True
        obj._mapped, obj._removed = True, True
        obj.close(999)
        obj.close(999)                            # second close: no-op
        obj.detach.assert_called_once()
        obj.unmap.assert_called_once()
        obj.destroy.assert_called_once_with(123)
        partial = screen_adaptive.SharedCapture.__new__(
            screen_adaptive.SharedCapture)
        partial.im = None
        partial.seg = screen_adaptive.Segment()
        partial.detach, partial.unmap, partial.destroy = Mock(), Mock(), Mock()
        partial._shmctl = Mock(return_value=0)
        partial._sid, partial._attached = 8, False
        partial._mapped, partial._removed = False, False
        partial.close(999)
        partial.detach.assert_not_called()
        partial._shmctl.assert_called_once_with(8, 0, None)  # IPC_RMID

    def test_gst_bus_drain_and_teardown_unrefs(self):
        g, glib = Mock(), Mock()
        g.gst_bus_pop_filtered = Mock(side_effect=[111, None])
        err = screen_adaptive._GError(1, 2, b'encoder exploded')
        def parse(msg, err_ref, debug_ref):
            ctypes.cast(err_ref, ctypes.POINTER(ctypes.c_void_p)
                        ).contents.value = ctypes.addressof(err)
            ctypes.cast(debug_ref, ctypes.POINTER(ctypes.c_void_p)
                        ).contents.value = None
        g.gst_message_parse_error = Mock(side_effect=parse)
        text = screen_adaptive._drain_bus(g, glib, 55)
        self.assertEqual(text, 'encoder exploded')
        g.gst_mini_object_unref.assert_called_once_with(111)
        glib.g_error_free.assert_called_once()
        g2 = Mock()
        screen_adaptive._teardown_gst(g2, 10, 11, 12, 13)
        g2.gst_element_set_state.assert_called_once_with(10, 1)
        self.assertEqual(
            sorted(c.args[0] for c in g2.gst_object_unref.call_args_list),
            [10, 11, 12, 13])

    # M18: combined ownership
    def test_status_never_starts_audio(self):
        ui = Combined(lambda cmd: 'live',
                      lambda cmd: 'idle' if cmd == 'status' else 'starting')
        ui.until = time.monotonic() + 30
        self.assertEqual(ui.request('status'), 'audio')
        self.assertEqual(ui.request('tick'), 'starting')

    def test_stop_unconfirmed_keeps_video_ownership(self):
        results = iter(['live', 'stopping'])      # first stop unconfirmed
        ui = Combined(
            lambda cmd: 'live' if cmd == 'status' else next(results),
            lambda cmd: 'idle')
        ui.owns_video = True
        self.assertEqual(ui.request('stop'), 'error')
        self.assertTrue(ui.owns_video)            # retry still possible
        self.assertEqual(ui.request('stop'), 'stopping')
        self.assertFalse(ui.owns_video)

    def test_audio_offline_does_not_block_video_stop(self):
        log = []
        def video(cmd):
            log.append('video ' + cmd)
            return 'live' if cmd == 'status' else 'stopping'
        ui = Combined(video, lambda cmd: 'offline')
        ui.owns_video = True
        self.assertEqual(ui.request('stop'), 'error')   # audio unconfirmed
        self.assertIn('video stop', log)                # but video stopped
        self.assertFalse(ui.owns_video)
        self.assertTrue(ui.owns_audio)

    def test_action_for_error_retries_sound(self):
        self.assertEqual(action_for('error'), 'sound')
        self.assertEqual(action_for('idle'), 'start')
        self.assertEqual(action_for('both'), 'stop')

    def test_read_label_fragmented(self):
        left, right = socket.socketpair()
        right.sendall(b'sta')
        threading.Timer(0.05, right.sendall, args=(b'rting',)).start()
        self.assertEqual(tv_combined._read_label(left), 'starting')
        right.sendall(b'garbage!')
        self.assertEqual(tv_combined._read_label(left), 'offline')
        left.close(); right.close()

    def test_poller_off_ui_thread(self):
        seen = []
        def request(cmd):
            seen.append(cmd)
            return 'live'
        poller = Poller(request, interval=0.01).start()
        try:
            deadline = time.monotonic() + 2
            while poller.state != 'live' and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(poller.state, 'live')
            poller.action('stop')
            while 'stop' not in seen and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIn('stop', seen)
            self.assertIn('tick', seen)
        finally:
            poller.close()


class AuthTest(unittest.TestCase):
    """A7: paired receiver accepted, unpaired/replay refused, compat explicit."""
    PING = bytes(4)
    SYNC = bytes.fromhex("19000000 434e5953 3412a5a5 00000000 0200 0410 042d d118 00")
    ACK = bytes.fromhex("18000000 5f505041 3412a5a5 00000000 04000000 03810000")
    STAR = bytes.fromhex("20000000 5252494d 3412a5a5 00000000 52415453 0005 d002 00127a00 1e00 0000")
    SECRET = bytes(range(32))

    def session(self, secret=SECRET, nonce=b'N'*16):
        auth = ld36_auth.Authenticator('ld36-tv', secret, nonce=nonce)
        m = Mirror(0x2DBA4BA6, lambda: 0, authenticator=auth)
        m.receive(self.PING); m.receive(self.SYNC)
        out = m.receive(self.ACK)
        self.assertEqual(m.phase, 'auth')
        self.assertEqual(out[0][4:8], b'AUTH')          # challenge issued
        self.assertIn(nonce, out[0])                  # with the nonce
        return m

    def answer_packet(self, secret=SECRET, nonce=b'N'*16, magic=0x2DBA4BA6):
        payload = ld36_auth.answer(secret, 'ld36-tv', nonce, magic)
        return struct.pack('<I4sII', 16+len(payload), b'AUTH', 0xA5A51234, 0) + payload

    def test_paired_receiver_reaches_streaming(self):
        m = self.session()
        with self.assertRaises(ProtocolError):
            m.receive(self.STAR)                        # STAR before AUTH
        self.assertEqual(m.phase, 'closed')             # B7: terminal
        m = self.session()
        self.assertEqual(m.receive(self.answer_packet()), [])
        self.assertTrue(m.authenticated)
        m.receive(self.STAR)
        self.assertEqual(m.phase, 'streaming')

    def test_unpaired_receiver_refused(self):
        m = self.session()
        with self.assertRaises(ProtocolError):
            m.receive(self.answer_packet(secret=b'X'*32))
        self.assertEqual(m.phase, 'closed')
        self.assertFalse(m.authenticated)

    def test_replay_refused(self):
        captured = self.answer_packet()
        m = self.session()
        m.receive(captured)
        with self.assertRaises(ProtocolError):          # same session again
            m.receive(captured)
        m2 = self.session(nonce=b'M'*16)                # new session/nonce
        with self.assertRaises(ProtocolError):
            m2.receive(captured)

    def test_compat_is_explicit_and_warns(self):
        mode, auth, warning = ld36_auth.policy({'LD36_AUTH': 'compat'})
        self.assertEqual((mode, auth), ('compat', None))
        self.assertIn('NAO autenticado', warning)
        m = Mirror(0x2DBA4BA6, lambda: 0)               # legacy flow intact
        m.receive(self.PING); m.receive(self.SYNC)
        self.assertEqual(m.receive(self.ACK), [])
        m.receive(self.STAR)
        self.assertEqual(m.phase, 'streaming')
        with self.assertRaises(ld36_auth.AuthError):
            ld36_auth.policy({'LD36_AUTH': 'required',
                              'LD36_PAIRING_FILE': '/nonexistent/pairing.json'})

    def test_pairing_store_rotate_revoke(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'pairing.json'
            ld36_auth.pair('ld36-tv', path, secret=self.SECRET)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(ld36_auth.load(path), ('ld36-tv', self.SECRET))
            mode, auth, _ = ld36_auth.policy(
                {'LD36_AUTH': 'required', 'LD36_PAIRING_FILE': str(path)})
            self.assertEqual(mode, 'required')
            self.assertIsNotNone(auth)
            ld36_auth.rotate(path)
            self.assertNotEqual(ld36_auth.load(path)[1], self.SECRET)
            self.assertTrue(ld36_auth.revoke(path))
            with self.assertRaises(ld36_auth.AuthError):
                ld36_auth.load(path)

class AuthE2ETest(unittest.TestCase):
    """A7 ponta a ponta sem receptor fisico: bundle -> receptor de
    referencia -> handshake Mirror completo ate streaming."""
    PING = AuthTest.PING; SYNC = AuthTest.SYNC
    ACK = AuthTest.ACK; STAR = AuthTest.STAR
    SECRET = bytes(range(32))

    def paired(self, td):
        pairing = Path(td) / 'pairing.json'
        ld36_auth.pair('ld36-tv', pairing, secret=self.SECRET)
        bundle = receiver_auth.export_bundle(pairing)
        store = Path(td) / 'receiver.json'
        receiver_auth.import_bundle(bundle, store)
        return pairing, bundle, store

    def handshake(self, pairing, receiver, nonce=b'N'*16):
        mode, auth, warning = ld36_auth.policy(
            {'LD36_AUTH': 'required', 'LD36_PAIRING_FILE': str(pairing)})
        auth.nonce = nonce
        m = Mirror(0x2DBA4BA6, lambda: 0, authenticator=auth)
        m.receive(self.PING); m.receive(self.SYNC)
        challenge = m.receive(self.ACK)[0]
        self.assertEqual(m.phase, 'auth')
        return m, challenge

    def test_bundle_to_streaming_loopback(self):
        with tempfile.TemporaryDirectory() as td:
            pairing, bundle, store = self.paired(td)
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
            receiver = receiver_auth.Receiver.from_store(store)
            self.assertEqual(receiver.fingerprint, bundle['fingerprint'])
            m, challenge = self.handshake(pairing, receiver)
            self.assertEqual(m.receive(receiver.answer(challenge)), [])
            self.assertTrue(m.authenticated)
            m.receive(self.STAR)
            self.assertEqual(m.phase, 'streaming')

    def test_tampered_bundle_refused(self):
        with tempfile.TemporaryDirectory() as td:
            _pairing, bundle, _store = self.paired(td)
            for key, value in (('secret', '00'*32), ('receiver_id', 'outra-tv'),
                               ('fingerprint', '0'*16), ('format', 'x')):
                bad = dict(bundle, **{key: value})
                with self.assertRaises(receiver_auth.ReceiverAuthError):
                    receiver_auth.validate_bundle(bad)

    def test_wrong_receiver_and_replay_refused(self):
        with tempfile.TemporaryDirectory() as td:
            pairing, _bundle, store = self.paired(td)
            receiver = receiver_auth.Receiver.from_store(store)
            other = receiver_auth.Receiver('outra-tv', self.SECRET)
            m, challenge = self.handshake(pairing, receiver)
            with self.assertRaises(receiver_auth.ReceiverAuthError):
                other.answer(challenge)      # nao queima a tentativa
            answer = receiver.answer(challenge)
            m.receive(answer)
            m2, _challenge2 = self.handshake(pairing, receiver, nonce=b'M'*16)
            with self.assertRaises(ProtocolError):
                m2.receive(answer)           # replay em sessao nova
            self.assertFalse(m2.authenticated)

    def test_rotation_invalidates_old_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            pairing, bundle, _store = self.paired(td)
            ld36_auth.rotate(pairing)
            receiver = receiver_auth.Receiver.from_bundle(bundle)
            m, challenge = self.handshake(pairing, receiver)
            with self.assertRaises(ProtocolError):
                m.receive(receiver.answer(challenge))

    def test_challenge_parser_strict(self):
        good = struct.pack('<I4sII', 16+len(ld36_auth.DOMAIN)+16+7, b'AUTH', 7, 0) + \
            ld36_auth.DOMAIN + b'N'*16 + b'ld36-tv'
        self.assertEqual(receiver_auth.parse_challenge(good),
                         (7, b'N'*16, 'ld36-tv'))
        for bad in (b'', good[:-1], good.replace(b'AUTH', b'XXXX'),
                    good.replace(ld36_auth.DOMAIN, b'X'*len(ld36_auth.DOMAIN))):
            with self.assertRaises(receiver_auth.ReceiverAuthError):
                receiver_auth.parse_challenge(bad)


class LowLd36Test(unittest.TestCase):
    """B6-B9 (auditoria 16/12/2026, achados baixos do LD36)."""
    PING = bytes(4)
    SYNC = bytes.fromhex("19000000 434e5953 3412a5a5 00000000 0200 0410 042d d118 00")
    ACK = bytes.fromhex("18000000 5f505041 3412a5a5 00000000 04000000 03810000")
    STAR = bytes.fromhex("20000000 5252494d 3412a5a5 00000000 52415453 0005 d002 00127a00 1e00 0000")
    CONFIG = bytes.fromhex("00000001 6742 00000001 6811")

    def streaming(self, now):
        m = Mirror(0x2DBA4BA6, lambda: now[0])
        for raw in (self.PING, self.SYNC, self.ACK, self.STAR):
            m.receive(raw)
        self.assertEqual(m.phase, 'streaming')
        return m

    # B6: sink environment / identity / stop tolerance
    def test_sink_env_is_minimal_allowlist(self):
        import chromium_audio
        hostile = {'LD_PRELOAD': '/tmp/evil.so', 'SSH_AUTH_SOCK': '/tmp/s',
                   'ALSA_CONFIG_PATH': '/etc/alsa.conf',
                   'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/dbus',
                   'HOME': '/root', 'PATH': '/tmp/evil'}
        for module in (audio, chromium_audio):
            env = module._child_env('/app/client', hostile)
            self.assertEqual(env['HOME'], '/app/client')
            self.assertEqual(env['PATH'], '/usr/bin:/bin')
            self.assertEqual(env['ALSA_CONFIG_PATH'], '/etc/alsa.conf')
            self.assertEqual(env['DBUS_SYSTEM_BUS_ADDRESS'],
                             'unix:path=/run/dbus')
            self.assertNotIn('LD_PRELOAD', env)
            self.assertNotIn('SSH_AUTH_SOCK', env)

    def test_sink_identity_opt_in_and_validated(self):
        import chromium_audio
        for module in (audio, chromium_audio):
            self.assertEqual(module._sink_identity({}, euid=0), {})
            self.assertEqual(
                module._sink_identity(
                    {'LD36_SINK_UID': '1001', 'LD36_SINK_GID': '1001'},
                    euid=0),
                {'user': 1001, 'group': 1001, 'extra_groups': []})
            for bad in ({'LD36_SINK_UID': '1001'},
                        {'LD36_SINK_UID': '0', 'LD36_SINK_GID': '0'},
                        {'LD36_SINK_UID': 'x', 'LD36_SINK_GID': '1'}):
                with self.assertRaises(ValueError):
                    module._sink_identity(bad, euid=0)
            # Unprivileged service cannot drop to another uid.
            with self.assertRaises(ValueError):
                module._sink_identity(
                    {'LD36_SINK_UID': '1001', 'LD36_SINK_GID': '1001'},
                    euid=1000)

    def test_relay_sink_gets_minimal_env_and_identity(self):
        import chromium_audio
        for module in (audio, chromium_audio):
            with tempfile.TemporaryDirectory() as td:
                app = Path(td)
                (app / 'client').mkdir()
                source, sink = Mock(), Mock()
                source.stdout = Mock()
                sink_uid = os.geteuid() or 1001  # root may drop to any
                env = {'LD_PRELOAD': '/tmp/evil.so',
                       'LD36_SINK_UID': str(sink_uid),
                       'LD36_SINK_GID': str(os.getegid() or 1001)}
                with patch.dict(os.environ, env, clear=False), \
                     patch.object(module.sp, 'Popen',
                                  side_effect=[source, sink]) as popen:
                    children = module.relay(app, 1000, 1000)
                sink_kwargs = popen.call_args_list[1].kwargs
                self.assertNotIn('LD_PRELOAD', sink_kwargs['env'])
                self.assertEqual(sink_kwargs['env']['PATH'], '/usr/bin:/bin')
                self.assertEqual(sink_kwargs['user'], sink_uid)
                self.assertEqual(sink_kwargs['extra_groups'], [])
                source.poll.return_value = sink.poll.return_value = 0
                module.stop(children)

    def test_stop_tolerant_per_process(self):
        import chromium_audio
        for module in (audio, chromium_audio):
            broken, healthy = Mock(), Mock()
            broken.poll.side_effect = RuntimeError('gone')
            broken.wait.side_effect = RuntimeError('gone')
            broken.kill.side_effect = RuntimeError('gone')
            healthy.poll.return_value = None
            self.assertEqual(module.stop([None, broken, healthy]), ())
            healthy.kill.assert_called_once()  # broken one did not block

    # B7: Mirror closes on ProtocolError, border types, post-STAR
    def test_mirror_closes_after_protocol_error(self):
        now = [0.0]
        m = self.streaming(now)
        with self.assertRaises(ProtocolError):
            m.receive(self.SYNC)  # non-PING after STAR: no renegotiation
        self.assertEqual(m.phase, 'closed')
        with self.assertRaises(TimeoutError):
            m.receive(self.PING)
        m = Mirror(1, lambda: 0)
        with self.assertRaises(ProtocolError):
            m.receive(b'\x10\0\0\0' + bytes(12))
        self.assertEqual(m.phase, 'closed')

    def test_mirror_border_types(self):
        for bad_magic in ('1', -1, 2**32, True, 1.5):
            with self.assertRaises(ProtocolError):
                Mirror(bad_magic, lambda: 0)
        with self.assertRaises(ProtocolError):
            Mirror(1, clock=42)
        now = [0.0]
        m = self.streaming(now)
        for bad in ('ping', 1234, None):
            mm = self.streaming(now)
            with self.assertRaises(ProtocolError):
                mm.receive(bad)
            self.assertEqual(mm.phase, 'closed')
        # bytes-like is accepted and normalized
        self.assertEqual(m.receive(bytearray(self.PING)), [self.PING])
        for kwargs in (dict(timestamp_ms='1'), dict(timestamp_ms=-1),
                       dict(timestamp_ms=0, angle=90.0),
                       dict(timestamp_ms=True)):
            mm = self.streaming(now)
            with self.assertRaises(ProtocolError):
                mm.video(self.CONFIG, **kwargs)
            self.assertEqual(mm.phase, 'closed')

    def test_stream_border_types(self):
        from aoa import AOA, simulate_start
        from stream import Stream
        def new_stream():
            a = AOA()
            simulate_start(a)
            a.confirm_reenumeration(0x18d1, 0x2d00, configuration=1,
                                    bulk_in=0x81, bulk_out=2)
            return Stream(a, clock=lambda: 0)
        s = new_stream()
        with self.assertRaises(ProtocolError):
            s.feed('ping')
        self.assertTrue(s.closed)
        s = new_stream()
        with self.assertRaises(ProtocolError):
            s.write_once(42)
        self.assertTrue(s.closed)
        with self.assertRaises(ProtocolError):
            Stream(object())

    # B8: parametrized socket/display, shared button helper
    def test_request_socket_path_parametrized(self):
        import tv_control
        import chromium_audio_button
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / 'toggle.sock')
            server = socket.socket(socket.AF_UNIX)
            server.bind(path)
            server.listen(1)
            def serve_once():
                conn, _ = server.accept()
                with conn:
                    conn.recv(32)
                    conn.sendall(b'idle')
            thread = threading.Thread(target=serve_once, daemon=True)
            thread.start()
            self.assertEqual(tv_control.request('status', path), 'idle')
            thread.join(timeout=2)
            server.close()
            self.assertEqual(tv_control.DEFAULT_SOCKET,
                             '/run/nura/ld36-live.sock')
            self.assertEqual(
                chromium_audio_button.request('status', path), 'offline')

    def test_display_parametrized_local_only(self):
        for module in (screen_source, screen_adaptive):
            self.assertEqual(module._display_name(None, {}), b':0')
            self.assertEqual(
                module._display_name(None, {'LD36_DISPLAY': ':1'}), b':1')
            self.assertEqual(module._display_name(':2.0', {}), b':2.0')
            for bad in ('host:0', ':0; rm', '', '0'):
                if bad == '':
                    continue  # empty falls back to :0
                with self.assertRaises(RuntimeError):
                    module._display_name(bad, {})

    def test_buttons_share_x11_helper(self):
        import chromium_audio_button
        import tv_control
        import x11_button
        for module in (tv_control, chromium_audio_button, tv_combined):
            source = Path(module.__file__).read_text()
            self.assertIn('from x11_button import floating_button', source)
            self.assertNotIn('cairo_xlib_surface_create', source)
        with self.assertRaises(ValueError):
            x11_button.floating_button(
                labels={}, get_state=lambda: 'idle',
                action_for=lambda s: 'status', on_action=lambda c: None,
                title_for=lambda s, t: t, subtitle_for=lambda s: '',
                display='host:0')

    # B9: PING rate limit without killing, Expose coalescing
    def test_ping_flood_coalesced_session_alive(self):
        now = [0.0]
        m = self.streaming(now)
        replies = sum(len(m.receive(self.PING)) for _ in range(200))
        self.assertLessEqual(replies, Mirror.PING_BURST)
        self.assertEqual(m.phase, 'streaming')  # not killed
        now[0] += 1.0  # bucket refills at PING_RATE/s
        replies = sum(len(m.receive(self.PING)) for _ in range(200))
        self.assertGreaterEqual(replies, 1)
        self.assertLessEqual(replies, int(Mirror.PING_RATE) + 1)
        self.assertEqual(m.phase, 'streaming')
        # Video still flows after the flood.
        self.assertTrue(m.video(self.CONFIG, 1))

    def test_stream_ping_flood_bounded(self):
        from aoa import AOA, simulate_start
        from stream import Stream
        a = AOA()
        simulate_start(a)
        a.confirm_reenumeration(0x18d1, 0x2d00, configuration=1,
                                bulk_in=0x81, bulk_out=2)
        s = Stream(a, magic=123, clock=lambda: 0)
        s.feed(self.PING + self.SYNC + self.ACK + self.STAR)
        s.feed(self.PING * 5000)  # one coalesced flood chunk
        self.assertFalse(s.closed)
        self.assertLessEqual(len(s.tx), 128)
        self.assertLessEqual(s.pending, Stream.LIMIT)
        for _ in range(20):
            s.tick()  # capped drains finish without error
        self.assertFalse(s.closed)
        self.assertFalse(s.rx)

    def test_expose_coalesced(self):
        import x11_button
        events = [(12, None)] * 50 + [(4, 'press'), (12, None),
                                      (5, 'release')]
        expose, others = x11_button.coalesce_events(events)
        self.assertTrue(expose)
        self.assertEqual(others, [(4, 'press'), (5, 'release')])
        expose, others = x11_button.coalesce_events([(4, 'press')])
        self.assertFalse(expose)
        self.assertEqual(others, [(4, 'press')])


if __name__=='__main__':
    unittest.main()

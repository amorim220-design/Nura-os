"""No device, network, display or capture needed."""
import io
import os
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
from tv_combined import Combined
import audio_reconnect as audio
import screen_link
import trial_ep0
import auth as ld36_auth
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
        self.assertEqual(self.ui.request(),'starting')
        self.v,self.a = 'live','idle'
        self.assertEqual(self.ui.request(),'starting')
        self.a = 'live'
        self.assertEqual(self.ui.request(),'both')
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

if __name__=='__main__':
    unittest.main()

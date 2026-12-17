"""In-memory dongle with fixed binary vectors independent of the serializer."""
import unittest
from mirror import MAX_PACKET, Mirror, ProtocolError


hexbytes = bytes.fromhex
PING = bytes(4)
SYNC = hexbytes("19000000 434e5953 3412a5a5 00000000 0200 0410 042d d118 00")
ACK = hexbytes("18000000 5f505041 3412a5a5 00000000 04000000 03810000")
STAR = hexbytes("20000000 5252494d 3412a5a5 00000000 52415453 0005 d002 00127a00 1e00 0000")
# EVIL = LIVE (reversed channel), 20 bytes, as sent by the physical
# receiver in streaming on 17/12/2026 (head from the device log).
LIVE = hexbytes("14000000 4556494c 20fa7265 00000000 00000000")
CONFIG = hexbytes("00000001 6742 00000001 6811")
IDR = hexbytes("00000001 65fa")
PFRAME = hexbytes("00000001 4101")


class Dongle(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.m = Mirror(0x2DBA4BA6, lambda: self.now)

    def handshake(self, star=STAR):
        self.assertEqual(self.m.receive(PING), [PING])
        self.assertEqual(self.m.receive(SYNC), [
            hexbytes("1c000000 434e5953 a64bba2d 3412a5a5 0200 0000 0100 0100 00000000"),
            hexbytes("1e000000 5f505041 a64bba2d 00000000 0a000000 0801 0300 3d00 0000 0000")])
        self.assertEqual(self.m.receive(ACK), [])
        self.assertEqual(self.m.receive(star), [
            hexbytes("30000000 5252494d a64bba2d 00000000 52415453 0005 d002 00127a00"
                     "8007 3804 00000000 00000000 00021000 80bb0000")])
        self.assertEqual(self.m.mode, (1280, 720, 8_000_000, 30))

    def test_dongle(self):
        self.handshake()
        self.assertEqual(self.m.video(CONFIG, 0x100000005, 90),
                         hexbytes("2c000000 5252494d a64bba2d 00000000 54414456"
                                  "05000000 5a000000 0c000000") + CONFIG)
        self.assertEqual(self.m.receive(PING), [PING])
        self.assertEqual(self.m.video(IDR, 6)[32:], IDR)
        self.assertEqual(self.m.video(PFRAME, 7)[32:], PFRAME)

    def test_default_mode(self):
        self.handshake(STAR[:20] + bytes([255])*10 + bytes(2))

    def test_retry_limit(self):
        self.m.receive(PING)
        control = self.m.receive(SYNC)[1]
        for self.now in range(1, 6):
            self.m.receive(PING)
            self.assertEqual(self.m.poll(), [control])
            self.assertEqual(self.m.poll(), [])
        self.now = 6
        self.assertRaises(TimeoutError, self.m.poll)

    def test_watchdog(self):
        self.handshake()
        self.now = 3
        self.m.receive(PING)
        self.now = 6
        self.assertEqual(self.m.poll(), [])
        self.now = 7
        self.assertRaises(TimeoutError, self.m.video, CONFIG, 1)
        self.assertRaises(TimeoutError, self.m.receive, PING)

    def fresh(self, phase='ping'):
        # B7: a ProtocolError closes the session, so each bad input
        # gets its own Mirror driven to the phase under test.
        self.now = 0
        self.m = Mirror(0x2DBA4BA6, lambda: self.now)
        if phase in ('sync', 'ack', 'star', 'streaming'):
            self.m.receive(PING)
        if phase in ('ack', 'star', 'streaming'):
            self.m.receive(SYNC)
        if phase in ('star', 'streaming'):
            self.m.receive(ACK)
        if phase == 'streaming':
            self.m.receive(STAR)
        return self.m

    def test_bad_input(self):
        self.assertRaises(ProtocolError, self.fresh().receive, SYNC)
        self.assertRaises(ProtocolError, self.fresh().video, CONFIG, 1)
        for raw in (SYNC[:-1], SYNC+SYNC, SYNC[:-1]+b'1', SYNC[:16]+b'\x01'+SYNC[17:], STAR):
            self.assertRaises(ProtocolError, self.fresh('sync').receive, raw)
        for raw in (ACK[:16]+bytes(8), ACK[:21]+bytes(3), STAR):
            self.assertRaises(ProtocolError, self.fresh('ack').receive, raw)
        self.assertRaises(ProtocolError, self.fresh('star').receive, STAR[:20]+bytes(12))

    def test_streaming_tolerates_idempotent_duplicates(self):
        # Physical receiver 17/12/2026: reached streaming, TV blinked,
        # then an unexpected packet closed the session. STAR and
        # MSG_SYNC ack repeats with identical content are tolerated.
        m = self.fresh('streaming')
        self.assertEqual(m.receive(STAR), [])
        self.assertEqual(m.receive(ACK), [])
        self.assertEqual(m.duplicates, 2)
        self.assertEqual(m.phase, 'streaming')
        self.assertEqual(m.receive(PING), [PING])
        self.assertEqual(m.video(CONFIG, 1)[32:], CONFIG)

    def test_streaming_accepts_live_liveness(self):
        m = self.fresh('streaming')
        self.now = 3
        self.assertEqual(m.receive(LIVE), [])
        self.assertEqual(m.phase, 'streaming')
        self.assertEqual(m.last_rx, 3)
        self.assertEqual(m.receive(PING), [PING])
        self.assertEqual(m.video(CONFIG, 1)[32:], CONFIG)
        # Wrong size or wrong phase still closes, identified.
        for phase, raw in (('streaming', hexbytes('18000000 4556494c 20fa7265 00000000 00000000 00000000')),
                           ('streaming', hexbytes('10000000 4556494c 20fa7265 00000000')),
                           ('star', LIVE)):
            m = self.fresh(phase)
            with self.assertRaises(ProtocolError) as ctx:
                m.receive(raw)
            self.assertIn('channel=EVIL', str(ctx.exception))
            self.assertEqual(m.phase, 'closed')

    def test_streaming_rejects_renegotiation_and_unknown(self):
        # STAR with a different mode is renegotiation, not a duplicate.
        other = STAR[:20] + hexbytes("8007 3804 00127a00 1e00 0000")
        m = self.fresh('streaming')
        with self.assertRaises(ProtocolError) as ctx:
            m.receive(other)
        self.assertIn('channel=RRIM', str(ctx.exception))
        self.assertIn('size=32', str(ctx.exception))
        self.assertEqual(m.phase, 'closed')
        # Unknown channel closes and identifies itself in the error.
        m = self.fresh('streaming')
        unknown = hexbytes("10000000 58585858 3412a5a5 00000000")
        with self.assertRaises(ProtocolError) as ctx:
            m.receive(unknown)
        self.assertIn('channel=XXXX', str(ctx.exception))
        self.assertIn('size=16', str(ctx.exception))
        self.assertIn('head=1000000058585858', str(ctx.exception))
        self.assertEqual(m.phase, 'closed')
        # Invalid _PPA in streaming is not a tolerated duplicate.
        m = self.fresh('streaming')
        with self.assertRaises(ProtocolError):
            m.receive(ACK[:16] + bytes(8))
        self.assertEqual(m.phase, 'closed')

    def test_nal_order(self):
        for bad in (b'', IDR, PFRAME, CONFIG[6:], CONFIG+PFRAME, CONFIG[:4]+CONFIG,
                    CONFIG+bytes(MAX_PACKET), CONFIG+b'\0\0\1'):
            self.assertRaises(ProtocolError, self.fresh('streaming').video, bad, 0)
        self.assertRaises(ProtocolError, self.fresh('streaming').video, CONFIG, 0, 5)
        self.fresh()
        self.handshake()
        self.assertEqual(self.m.video(CONFIG+IDR, 1)[32:], CONFIG+IDR)


if __name__ == "__main__":
    unittest.main(verbosity=2)

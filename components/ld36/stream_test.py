"""Simulated EP0 through bulk. No real endpoint, cable or screen."""
import unittest
import struct
from aoa import AOA, Stall, simulate_start
from stream import Stream
from mirror import ProtocolError, MAX_PACKET
from test_mirror import PING, SYNC, ACK, STAR, CONFIG, IDR, PFRAME

HANDSHAKE = PING + SYNC + ACK + STAR

def new():
    a = AOA()
    simulate_start(a)
    a.confirm_reenumeration(0x18d1,0x2d00,configuration=1,bulk_in=0x81,bulk_out=2)
    return a

class EndToEnd(unittest.TestCase):
    def test_fragmentation(self):
        for i in range(len(HANDSHAKE)+1):
            s = Stream(new(),magic=123,clock=lambda:1)
            for chunk in [HANDSHAKE[:i],HANDSHAKE[i:]]:
                s.feed(chunk)
            self.assertEqual(s.session.phase,'streaming')
            for t,buf in enumerate([CONFIG,IDR,PFRAME]):
                s.video(buf,t)
            output = bytearray()
            def short(buf):
                output.extend(buf[:3])
                return min(len(buf),3)
            def busy(buf):
                raise BlockingIOError()
            self.assertEqual(s.write_once(busy),0)
            while s.pending:
                self.assertGreater(s.write_once(short),0)
            self.assertEqual(output[:4],PING)
            pos = 4
            for size in (28,30,48):
                self.assertEqual(struct.unpack_from('<I',output,pos)[0],size)
                pos += size
            for buf in [CONFIG,IDR,PFRAME]:
                self.assertEqual(output[pos+16:pos+20],b'TADV')
                self.assertEqual(output[pos+32:pos+32+len(buf)],buf)
                pos += 32+len(buf)
            self.assertEqual(pos,len(output))

    def test_disconnect(self):
        a=AOA()
        simulate_start(a)
        with self.assertRaises(Stall):
            Stream(a)
        a=new()
        s=Stream(a)
        s.feed(HANDSHAKE)
        a.disconnect()
        with self.assertRaises(Stall):
            s.write_once(lambda _: self.fail("write after disconnect"))
        self.assertTrue(s.closed)
        self.assertFalse(s.pending)

    def test_lengths_and_pressure(self):
        # PING floods no longer error here: replies are rate-limited
        # and coalesced without killing the session (B9, combined_test).
        for raw in [struct.pack('<I',MAX_PACKET+1),b'\x04\0\0\0']:
            s=Stream(new())
            with self.assertRaises(ProtocolError):
                s.feed(raw)
            self.assertTrue(s.closed)
            self.assertFalse(s.pending)

    def test_partial_timeout(self):
        now=0
        s=Stream(new(),clock=lambda:now)
        s.feed(PING+SYNC[:3])
        now=4
        with self.assertRaises(TimeoutError):
            s.tick()
        self.assertFalse(s.rx)
        self.assertFalse(s.tx)

    def test_io_error(self):
        def unplug(buf):
            raise BrokenPipeError()
        s=Stream(new())
        s.feed(PING)
        with self.assertRaises(BrokenPipeError):
            s.write_once(unplug)
        self.assertTrue(s.closed)

if __name__=='__main__':
    unittest.main(verbosity=2)

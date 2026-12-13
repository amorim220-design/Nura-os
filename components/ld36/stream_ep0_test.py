import unittest
from stream_ep0 import ControlLab, descriptors
from aoa_test import GET, IDENTITY, START, PROFILE
from aoa import Stall
from stream import Stream
from stream_test import HANDSHAKE, CONFIG, IDR

def event(data):
    return data + bytes.fromhex("04000000")

def prepare():
    c=ControlLab()
    assert c.setup(event(GET))==("write",b"\x01\0")
    c.complete(2)
    for request,payload in IDENTITY:
        assert c.setup(event(request))==("read",len(payload))
        c.complete(payload)
    assert c.setup(event(START))==("read",0)
    return c

class TestEP0(unittest.TestCase):
    def test_binary(self):
        self.assertEqual(descriptors(),bytes.fromhex("""
          03000000 42000000 c3000000 03000000 03000000
          0904000002ffff0000 07058102400000 07050202400000
          0904000002ffff0000 07058102000200 07050202000200"""))
    def test_pending(self):
        self.assertRaises(Stall,prepare().reenumerate,**PROFILE)
    def test_short(self):
        c=ControlLab()
        c.setup(event(GET))
        self.assertRaises(Stall,c.complete,1)
    def test_flow(self):
        c=prepare()
        c.complete(b"")
        stream=Stream(c.reenumerate(**PROFILE))
        for byte in HANDSHAKE:
            stream.feed(bytes([byte]))
        stream.video(CONFIG,0)
        stream.video(IDR,1)
        self.assertEqual(stream.session.phase,"streaming")
        self.assertEqual(bytes(stream.tx[-1])[32:],IDR)
if __name__=="__main__":
    unittest.main(verbosity=2)

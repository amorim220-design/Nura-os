"""Independent EP0 byte vectors. No USB or network access."""
import unittest
from aoa import AOA, Stall, simulate_start


GET = bytes.fromhex("c033 0000 0000 0200")
START = bytes.fromhex("4035 0000 0000 0000")
IDENTITY = [
    (bytes.fromhex("4034 0000 0000 0700"), b"onebit\0"),
    (bytes.fromhex("4034 0000 0100 1b00"), b"sagetech.onebit.onlymirror\0"),
    (bytes.fromhex("4034 0000 0300 0400"), b"1.0\0"),
]
PROFILE = dict(vid=0x18d1, pid=0x2d00, configuration=1, bulk_in=0x81, bulk_out=2)


class TestAOA(unittest.TestCase):
    def test_full_sequence(self):
        a = AOA()
        self.assertRaises(Stall, a.require_ready)
        self.assertEqual(a.control(GET), bytes([1, 0]))
        for setup, data in reversed(IDENTITY):
            self.assertEqual(a.control(setup, data), b"")
        self.assertEqual(a.control(START), b"")
        self.assertEqual(a.phase, "pending_reenumeration")
        self.assertRaises(Stall, a.require_ready)
        a.confirm_reenumeration(**PROFILE)
        a.require_ready()
        self.assertEqual(a.endpoints, (0x81, 2))
        a.disconnect()
        self.assertIsNone(a.endpoints)
        self.assertRaises(Stall, a.require_ready)
        self.assertRaises(Stall, a.confirm_reenumeration, **PROFILE)

    def test_bad_setup(self):
        for setup in ("c051000000000200", "4033000000000200", "c133000000000200",
                      "c033000001000200", "c033000000000100", "c033010000000200", "c033"):
            self.assertRaises(Stall, AOA().control, bytes.fromhex(setup))
        self.assertRaises(Stall, AOA().control, GET, b"xx")
        self.assertRaises(Stall, AOA().control, START)

    def test_bad_strings(self):
        for setup, data in (("4034000006000200", b"a\0"), ("4034000002000101", b"a"*256+b"\0"),
                            ("4034000002000200", b"\xff\0"), ("4034000002000200", b"aa"),
                            ("4034000002000200", b"\0\0"), ("4034000002000300", b"a\0"),
                            ("4034000000000400", b"bad\0"), ("4034000002000000", b"")):
            a = AOA()
            a.control(GET)
            self.assertRaises(Stall, a.control, bytes.fromhex(setup), data)
            self.assertFalse(a.ready)
            self.assertRaises(Stall, a.control, START)

    def test_optional_fields_and_limit(self):
        a = AOA()
        a.control(GET)
        for setup, data in IDENTITY:
            a.control(setup, data)
        a.control(bytes.fromhex("4034 0000 0200 0001"), b"x"*255+b"\0")
        a.control(bytes.fromhex("4034 0000 0400 0100"), b"\0")
        a.control(bytes.fromhex("4034 0000 0500 0300"), "ç\0".encode())
        a.control(START)
        self.assertFalse(a.ready)

    def test_missing_identity(self):
        for i in range(3):
            a = AOA()
            a.control(GET)
            for setup, data in IDENTITY[:i] + IDENTITY[i+1:]:
                a.control(setup, data)
            self.assertRaises(Stall, a.control, START)

    def test_enumeration_refused(self):
        self.assertRaises(Stall, AOA().confirm_reenumeration, **PROFILE)
        for change in (dict(vid=1), dict(pid=0x2d01), dict(configuration=0),
                       dict(bulk_in=0x80), dict(bulk_in=0x91), dict(bulk_out=0x81),
                       dict(bulk_out=0), dict(configuration=True)):
            a = AOA()
            simulate_start(a)
            self.assertRaises(Stall, a.confirm_reenumeration, **dict(PROFILE, **change))
            self.assertRaises(Stall, a.require_ready)


if __name__ == "__main__":
    unittest.main(verbosity=2)

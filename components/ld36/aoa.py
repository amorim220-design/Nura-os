"""Offline AOA 1.0 peripheral simulation for LD36. No USB backend."""
import struct


SETUP = struct.Struct("<BBHHH")
GET_PROTOCOL, SEND_STRING, START = 51, 52, 53  # decimal per AOSP
EXPECTED = {0: "onebit", 1: "sagetech.onebit.onlymirror", 3: "1.0"}


class Stall(ValueError):
    """Simulated refusal. A new AOA instance is required after a failed transfer."""


class AOA:
    """One simulated attachment. Only vendor/device requests enter control()."""
    def __init__(self):
        self.phase = "initial"
        self._matched = set()
        self.endpoints = None

    @property
    def ready(self):
        return self.phase == "configured" and self.endpoints is not None

    def require_ready(self):
        if not self.ready:
            raise Stall("bulk transfer unavailable")

    def disconnect(self):
        self._matched.clear()
        self.endpoints = None
        self.phase = "closed"

    def _reject(self, reason):
        self.disconnect()
        raise Stall(reason)

    def control(self, setup, data=b""):
        """Return the simulated IN payload or empty bytes for accepted OUT."""
        if not isinstance(setup, bytes) or len(setup) != SETUP.size or not isinstance(data, bytes):
            self._reject("invalid control transfer")
        kind, req, value, index, length = SETUP.unpack(setup)
        if value != 0:
            self._reject("nonzero wValue")
        if self.phase == "initial" and (kind, req, index, length) == (0xc0, GET_PROTOCOL, 0, 2):
            if data:
                self._reject("unexpected OUT data")
            self.phase = "identifying"
            return b"\x01\x00"
        if self.phase != "identifying" or kind != 0x40 or length != len(data):
            self._reject("wrong sequence, request type or length")
        if req == SEND_STRING:
            if index > 5 or not 1 <= length <= 256 or data[-1] or 0 in data[:-1]:
                self._reject("invalid string framing")
            try:
                text = data[:-1].decode("utf-8")
            except UnicodeDecodeError:
                self._reject("invalid UTF-8")
            if index in EXPECTED:
                if text != EXPECTED[index]:
                    self._reject("accessory outside LD36 profile")
                self._matched.add(index)
            # Do not store description, URI or serial. Never follow host-provided URIs.
            return b""
        if req == START and index == 0 and not data and self._matched == EXPECTED.keys():
            self.phase = "pending_reenumeration"
            return b""
        self._reject("unsupported request or incomplete profile")

    def confirm_reenumeration(self, vid, pid, *, configuration, bulk_in, bulk_out):
        """External simulator event only. No changes to the actual USB controller."""
        if self.phase != "pending_reenumeration":
            self._reject("unexpected enumeration")
        if not all(type(v) is int for v in (vid, pid, configuration, bulk_in, bulk_out)):
            self._reject("non-integer descriptor")
        if (vid, pid, configuration) != (0x18d1, 0x2d00, 1):
            self._reject("unexpected USB profile")
        if not (0x81 <= bulk_in <= 0x8f and 1 <= bulk_out <= 15):
            self._reject("incorrect bulk addresses")
        self.endpoints = (bulk_in, bulk_out)
        self.phase = "configured"


def simulate_start(device):
    """Synthetic host requests, stopping before re-enumeration."""
    if not isinstance(device, AOA):
        raise Stall("simulate_start requires an AOA instance")
    if device.control(bytes.fromhex("c0 33 0000 0000 0200")) != b"\x01\x00":
        raise Stall("AOA version mismatch")
    for index, text in EXPECTED.items():
        payload = text.encode("utf-8") + b"\0"
        device.control(SETUP.pack(0x40, SEND_STRING, 0, index, len(payload)), payload)
    device.control(bytes.fromhex("40 35 0000 0000 0000"))

"""NURA LD36 Mirror v2. Pure packet handling, no device or network access."""
import re
import secrets
import struct
import time
from typing import NamedTuple


PING = bytes(4)
MAX_PACKET = 1024 * 1024 + 64  # LD36Protocol.java
HEADER = struct.Struct("<I4sII")
START_CODE = re.compile(b"\x00\x00\x00?\x01")


class Mode(NamedTuple):
    width: int
    height: int
    bitrate: int
    fps: int


class ProtocolError(ValueError):
    pass


class Mirror:
    """One session per attachment. Serialize all calls and outgoing packets."""
    def __init__(self, magic=None, clock=time.monotonic, authenticator=None):
        self.magic = secrets.randbits(32) if magic is None else magic
        self.clock = clock
        # A7: when set, STAR/streaming require a paired receiver to
        # answer the AUTH challenge; None keeps the legacy flow.
        self.authenticator = authenticator
        self.authenticated = authenticator is None
        self.phase = "ping"
        self.mode = None
        self.last_rx = clock()
        self.video_phase = "sps"

    def _packet(self, channel, payload, value=0):
        return HEADER.pack(16 + len(payload), channel, self.magic, value) + payload

    def _sync_control(self):
        # Preserve the app's exact 10-byte MSG_SYNC, including length 08.
        return self._packet(b"_PPA", bytes.fromhex("0a000000 0801 0300 3d00 0000 0000"))

    def _check(self):
        now = self.clock()
        if self.phase == "closed" or now - self.last_rx >= 4:
            self.phase = "closed"
            raise TimeoutError("LD36 session closed")
        return now

    def poll(self):
        """Call regularly even without input. Never produces bursts on late polls."""
        now = self._check()
        if self.phase == "ack" and now >= self.retry_at:
            if self.attempts >= 6:
                self.phase = "closed"
                raise TimeoutError("MSG_SYNC not acknowledged")
            self.attempts += 1
            self.retry_at = now + 1
            return [self._sync_control()]
        return []

    def receive(self, raw):
        """Consume exactly one complete packet. Discard session on protocol error."""
        now = self._check()
        if raw == PING:
            if self.phase == "ping":
                self.phase = "sync"
            self.last_rx = now
            return [PING]
        if not 16 <= len(raw) <= MAX_PACKET:
            raise ProtocolError("invalid packet size")
        size, channel, peer, _ = HEADER.unpack_from(raw)
        if size != len(raw):
            raise ProtocolError("length mismatch")
        if self.phase == "sync" and channel == b"CNYS" and size == 25:
            version, _, _, _, metadata = struct.unpack_from("<4HB", raw, 16)
            if version != 2 or metadata:
                raise ProtocolError("unsupported SYNC")
            reply = self._packet(b"CNYS", struct.pack("<4HI", 2, 0, 1, 1, 0), peer)
            self.phase, self.retry_at, self.attempts = "ack", now + 1, 1
            out = [reply, self._sync_control()]
        elif self.phase == "ack" and channel == b"_PPA" and size >= 22:
            n, length, msg = struct.unpack_from("<IBB", raw, 16)
            # Kit ACK counts type + payload; observed MSG_SYNC counts payload.
            if n != size - 20 or length not in (n - 1, n - 2) or msg != 0x81:
                raise ProtocolError("invalid MSG_SYNC ack")
            if self.authenticator is not None:
                self.phase = "auth"
                out = [self._packet(b"AUTH",
                                    self.authenticator.challenge_payload())]
            else:
                self.phase, out = "star", []
        elif self.phase == "auth" and channel == b"AUTH":
            # Raises AuthError (a ValueError) on unpaired/replayed
            # answers; the session is discarded by the caller.
            try:
                self.authenticator.verify(raw[16:], self.magic)
            except ValueError as exc:
                self.phase = "closed"
                raise ProtocolError(str(exc)) from exc
            self.authenticated = True
            self.phase, out = "star", []
        elif self.phase == "star" and channel == b"RRIM" and size == 32 and raw[16:20] == b"RATS":
            w, h, bitrate, fps, _ = struct.unpack_from("<HHIHH", raw, 20)
            if (w, h, bitrate) == (65535, 65535, 0xffffffff):
                w, h, bitrate = 1280, 720, 8_000_000
            if fps in (0, 65535):
                fps = 30
            # Local admission limits, not claims about the hardware encoder.
            if not (0 < w <= 1920 and 0 < h <= 1920 and w*h <= 1920*1080
                    and 0 < bitrate <= 40_000_000 and fps <= 60):
                raise ProtocolError("unsupported STAR profile")
            reply = struct.pack("<4sHHIHHIIBBHI", b"RATS", w, h, bitrate,
                                1920, 1080, 0, 0, 0, 2, 16, 48000)
            self.mode, self.phase = Mode(w, h, bitrate, fps), "streaming"
            out = [self._packet(b"RRIM", reply)]
        else:
            raise ProtocolError("unexpected packet during " + self.phase)
        self.last_rx = now
        return out

    def video(self, annex_b, timestamp_ms, angle=0):
        """Frame one Annex-B encoder buffer. Does not decode the bitstream."""
        self._check()
        if self.phase != "streaming":
            raise ProtocolError("STAR required")
        if angle not in (0, 90, 180, 270) or not 5 <= len(annex_b) <= MAX_PACKET - 32:
            raise ProtocolError("invalid angle or buffer size")
        if not annex_b.startswith(b"\0\0\0\1"):
            raise ProtocolError("four-byte Annex-B start required")
        state = self.video_phase
        pos = 0
        for match in START_CODE.finditer(annex_b):
            if (pos and match.start() <= pos) or match.end() >= len(annex_b):
                raise ProtocolError("empty NAL")
            pos = match.end()
            header = annex_b[pos]
            kind = header & 31
            if header & 128 or kind not in (1, 5, 6, 7, 8, 9, 12):
                raise ProtocolError("unsupported NAL")
            if kind == 7:
                state = "pps"
            elif kind == 8:
                if state == "sps":
                    raise ProtocolError("SPS required")
                state = "idr"
            elif kind == 5:
                if state not in ("idr", "ready"):
                    raise ProtocolError("SPS/PPS required")
                state = "ready"
            elif kind == 1 and state != "ready":
                raise ProtocolError("IDR required")
        payload = struct.pack("<4sIII", b"TADV", timestamp_ms & 0xffffffff, angle, len(annex_b))
        packet = self._packet(b"RRIM", payload + annex_b)
        self.video_phase = state
        return packet

"""NURA LD36 Mirror v2. Pure packet handling, no device or network access.

Session phases: ping -> sync -> ack -> [auth] -> star -> streaming.
After STAR (streaming) the receiver message defined by the wire
format is the 4-byte zero PING heartbeat, answered with the same 4
bytes. The physical receiver may repeat the STAR request or the
MSG_SYNC ack after streaming starts (observed 17/12/2026: session
reached streaming, TV blinked, then an unexpected packet closed it);
exact idempotent duplicates of those two packets are tolerated and
counted in ``duplicates``. The receiver also sends a 20-byte EVIL
(LIVE, channels are reversed) liveness packet in streaming
(observed 17/12/2026); it only refreshes liveness, no reply is
defined for it. There is still no renegotiation: a STAR
with a different mode, or any other packet in streaming, is a
ProtocolError and closes the session (B7). The error names the
channel, size and first bytes so the next physical log identifies
the packet. Every ProtocolError closes the session; create a new
Mirror for a new attachment instead of reusing a failed one.
"""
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


def _is_int(value):
    return type(value) is int  # bool is not an int at this border


class Mirror:
    """One session per attachment. Serialize all calls and outgoing packets.

    PING replies are rate-limited with a token bucket (burst 8,
    refill 4/s): excess heartbeats still prove liveness and keep the
    session open, they just get no echo, so a PING flood cannot make
    us flood back or fill the TX queue (B9).
    """
    PING_BURST = 8
    PING_RATE = 4.0  # replies per second

    def __init__(self, magic=None, clock=time.monotonic, authenticator=None):
        if magic is not None and not (_is_int(magic) and 0 <= magic < 2**32):
            raise ProtocolError("magic must be a 32-bit int")
        if not callable(clock):
            raise ProtocolError("clock must be callable")
        if authenticator is not None and not (
                callable(getattr(authenticator, "challenge_payload", None))
                and callable(getattr(authenticator, "verify", None))):
            raise ProtocolError("authenticator lacks challenge/verify")
        self.magic = secrets.randbits(32) if magic is None else magic
        self.clock = clock
        self._ping_tokens = float(self.PING_BURST)
        self._ping_refill_at = None
        # A7: when set, STAR/streaming require a paired receiver to
        # answer the AUTH challenge; None keeps the legacy flow.
        self.authenticator = authenticator
        self.authenticated = authenticator is None
        self.phase = "ping"
        self.mode = None
        self.duplicates = 0  # tolerated STAR/MSG_SYNC repeats in streaming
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

    def _fail(self, reason):
        """Protocol errors are terminal for this session (B7)."""
        self.phase = "closed"
        raise ProtocolError(reason)

    def _ping_reply(self, now):
        if self._ping_refill_at is None:
            self._ping_refill_at = now
        elapsed = max(0.0, now - self._ping_refill_at)
        self._ping_refill_at = now
        self._ping_tokens = min(float(self.PING_BURST),
                                self._ping_tokens + elapsed * self.PING_RATE)
        if self._ping_tokens < 1:
            return []  # coalesced: liveness noted, no echo (B9)
        self._ping_tokens -= 1
        return [PING]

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

    def _msg_sync_ack_ok(self, raw, size):
        if size < 22:
            return False
        n, length, msg = struct.unpack_from("<IBB", raw, 16)
        # Kit ACK counts type + payload; observed MSG_SYNC counts payload.
        return n == size - 20 and length in (n - 1, n - 2) and msg == 0x81

    def _star_mode(self, raw, size):
        """Normalized Mode from a STAR packet, or None if not STAR."""
        if size != 32 or raw[16:20] != b"RATS":
            return None
        w, h, bitrate, fps, _ = struct.unpack_from("<HHIHH", raw, 20)
        if (w, h, bitrate) == (65535, 65535, 0xffffffff):
            w, h, bitrate = 1280, 720, 8_000_000
        if fps in (0, 65535):
            fps = 30
        return Mode(w, h, bitrate, fps)

    def _unexpected(self, raw, channel, size):
        head = raw[:16].hex()
        name = "".join(chr(c) if 32 <= c < 127 else "." for c in channel)
        self._fail("unexpected packet during %s channel=%s size=%d head=%s"
                   % (self.phase, name, size, head))

    def receive(self, raw):
        """Consume exactly one complete packet.

        Types are validated at the border (B7): bytes-like only.
        Any ProtocolError closes the session.
        """
        now = self._check()
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            self._fail("packet must be bytes-like")
        raw = bytes(raw)
        if raw == PING:
            if self.phase == "ping":
                self.phase = "sync"
            self.last_rx = now
            return self._ping_reply(now)
        if not 16 <= len(raw) <= MAX_PACKET:
            self._fail("invalid packet size")
        size, channel, peer, _ = HEADER.unpack_from(raw)
        if size != len(raw):
            self._fail("length mismatch")
        if self.phase == "sync" and channel == b"CNYS" and size == 25:
            version, _, _, _, metadata = struct.unpack_from("<4HB", raw, 16)
            if version != 2 or metadata:
                self._fail("unsupported SYNC")
            reply = self._packet(b"CNYS", struct.pack("<4HI", 2, 0, 1, 1, 0), peer)
            self.phase, self.retry_at, self.attempts = "ack", now + 1, 1
            out = [reply, self._sync_control()]
        elif self.phase == "ack" and channel == b"_PPA" and size >= 22:
            if not self._msg_sync_ack_ok(raw, size):
                self._fail("invalid MSG_SYNC ack")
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
        elif self.phase == "star" and channel == b"RRIM" \
                and self._star_mode(raw, size) is not None:
            mode = self._star_mode(raw, size)
            w, h, bitrate, fps = mode
            # Local admission limits, not claims about the hardware encoder.
            if not (0 < w <= 1920 and 0 < h <= 1920 and w*h <= 1920*1080
                    and 0 < bitrate <= 40_000_000 and fps <= 60):
                self._fail("unsupported STAR profile")
            reply = struct.pack("<4sHHIHHIIBBHI", b"RATS", w, h, bitrate,
                                1920, 1080, 0, 0, 0, 2, 16, 48000)
            self.mode, self.phase = mode, "streaming"
            out = [self._packet(b"RRIM", reply)]
        elif self.phase == "streaming" and channel == b"RRIM" \
                and self._star_mode(raw, size) == self.mode:
            # Idempotent STAR repeat (same normalized mode): the
            # receiver may resend it after streaming starts. No
            # renegotiation, no reply, session stays open.
            self.duplicates += 1
            out = []
        elif self.phase == "streaming" and channel == b"_PPA" \
                and self._msg_sync_ack_ok(raw, size):
            # Idempotent MSG_SYNC ack repeat after streaming starts.
            self.duplicates += 1
            out = []
        elif self.phase == "streaming" and channel == b"EVIL" \
                and size == 20:
            # LIVE liveness from the physical receiver (header + 4
            # payload bytes, observed 17/12/2026). No reply defined;
            # last_rx refresh below is the whole handling.
            out = []
        else:
            self._unexpected(raw, channel, size)
        self.last_rx = now
        return out

    def video(self, annex_b, timestamp_ms, angle=0):
        """Frame one Annex-B encoder buffer. Does not decode the bitstream."""
        self._check()
        if self.phase != "streaming":
            self._fail("STAR required")
        if not isinstance(annex_b, (bytes, bytearray, memoryview)):
            self._fail("frame must be bytes-like")
        annex_b = bytes(annex_b)
        if not _is_int(timestamp_ms) or timestamp_ms < 0:
            self._fail("timestamp_ms must be a non-negative int")
        if not _is_int(angle) or angle not in (0, 90, 180, 270) \
                or not 5 <= len(annex_b) <= MAX_PACKET - 32:
            self._fail("invalid angle or buffer size")
        if not annex_b.startswith(b"\0\0\0\1"):
            self._fail("four-byte Annex-B start required")
        state = self.video_phase
        pos = 0
        for match in START_CODE.finditer(annex_b):
            if (pos and match.start() <= pos) or match.end() >= len(annex_b):
                self._fail("empty NAL")
            pos = match.end()
            header = annex_b[pos]
            kind = header & 31
            if header & 128 or kind not in (1, 5, 6, 7, 8, 9, 12):
                self._fail("unsupported NAL")
            if kind == 7:
                state = "pps"
            elif kind == 8:
                if state == "sps":
                    self._fail("SPS required")
                state = "idr"
            elif kind == 5:
                if state not in ("idr", "ready"):
                    self._fail("SPS/PPS required")
                state = "ready"
            elif kind == 1 and state != "ready":
                self._fail("IDR required")
        payload = struct.pack("<4sIII", b"TADV", timestamp_ms & 0xffffffff, angle, len(annex_b))
        packet = self._packet(b"RRIM", payload + annex_b)
        self.video_phase = state
        return packet

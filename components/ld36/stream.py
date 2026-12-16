"""Bounded Mirror stream adapter. No USB or file descriptors."""
from collections import deque
import struct
from mirror import Mirror, ProtocolError, MAX_PACKET
from aoa import Stall


class Stream:
    """One instance per confirmed AOA generation. Calls must be serialized."""
    LIMIT = 2 * MAX_PACKET
    # Bound work per feed/tick call (B9): a chunk coalescing thousands
    # of 4-byte PINGs is drained over subsequent ticks instead of in
    # one unbounded loop; leftover bytes stay buffered (capped below).
    MAX_PACKETS_PER_DRAIN = 512

    def __init__(self, accessory, **options):
        if not callable(getattr(accessory, "require_ready", None)):
            raise ProtocolError("accessory lacks require_ready")
        accessory.require_ready()
        self.accessory = accessory
        self.session = Mirror(**options)
        self.rx = bytearray()
        self.tx = deque()
        self.pending = 0
        self.closed = False

    def close(self):
        self.closed = True
        self.rx.clear()
        self.tx.clear()
        self.pending = 0
        self.session.phase = "closed"

    def _check(self):
        if self.closed:
            raise ProtocolError("stream closed")
        try:
            self.accessory.require_ready()
        except Stall:
            self.close()
            raise

    def _enqueue(self, packets):
        for packet in packets:
            if self.pending + len(packet) > self.LIMIT or len(self.tx) >= 128:
                raise ProtocolError("output backlog")
            self.tx.append(memoryview(packet))
            self.pending += len(packet)

    def _drain_rx(self):
        start = 0
        packets = 0
        while len(self.rx) - start >= 4 and packets < self.MAX_PACKETS_PER_DRAIN:
            n, = struct.unpack_from("<I", self.rx, start)
            if n and not 16 <= n <= MAX_PACKET:
                raise ProtocolError("bad length")
            end = start + (n or 4)
            if end > len(self.rx):
                break
            self._enqueue(self.session.receive(bytes(self.rx[start:end])))
            start = end
            packets += 1
        del self.rx[:start]

    def tick(self):
        self._check()
        try:
            self._drain_rx()  # leftover from a capped feed (B9)
            self._enqueue(self.session.poll())
        except (ProtocolError, TimeoutError):
            self.close()
            raise

    def feed(self, chunk):
        """Accept a partial length, partial body, or multiple packets per read."""
        self._check()
        try:
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise ProtocolError("chunk must be bytes-like")
            if len(chunk) > MAX_PACKET:
                raise ProtocolError("read too large")
            if len(self.rx) + len(chunk) > self.LIMIT:
                raise ProtocolError("input backlog")
            self.rx.extend(chunk)
            self._drain_rx()
            self.tick()
        except (ProtocolError, TimeoutError):
            self.close()
            raise

    def video(self, annex_b, timestamp_ms, angle=0):
        self.tick()
        try:
            self._enqueue([self.session.video(annex_b, timestamp_ms, angle)])
        except (ProtocolError, TimeoutError):
            self.close()
            raise

    def write_once(self, write):
        """write(view) -> accepted byte count. Retain all bytes on EAGAIN."""
        if not callable(write):
            self.close()
            raise ProtocolError("write must be callable")
        self.tick()
        if not self.tx:
            return 0
        view = self.tx[0]
        try:
            n = write(view)
        except (BlockingIOError, InterruptedError):
            return 0
        except OSError:
            self.close()
            raise
        if type(n) is not int or not 0 <= n <= len(view):
            self.close()
            raise ProtocolError("bad write count")
        if n == len(view):
            self.tx.popleft()
        elif n:
            self.tx[0] = view[n:]
        self.pending -= n
        return n

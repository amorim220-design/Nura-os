"""Central USB bulk writer: capped chunks, deadline, RX drain (M14).

Every bulk write in the LD36 path goes through here so chunking is
consistent: at most CHUNK bytes per os.write, the fd is nonblocking,
waiting is bounded by a monotonic deadline, and `between` (a
nonblocking RX drain) runs between chunks and while blocked, so a
slow adapter cannot starve heartbeat processing until the session
tick declares a timeout with PINGs still queued.
"""
import os
import select
import time

CHUNK = 4096


def writer(fd, deadline=None, timeout=4.0, between=None):
    """Return write(view) -> accepted count, for Stream.write_once().

    Raises TimeoutError when the deadline passes without progress;
    the caller decides whether that ends the session. A zero-length
    view writes nothing and returns 0.
    """
    os.set_blocking(fd, False)

    def write(view):
        if not view:
            return 0
        chunk = memoryview(view)[:CHUNK]
        end = deadline if deadline is not None else time.monotonic() + timeout
        while True:
            if between is not None:
                between()
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('USB bulk write deadline')
            if not select.select([], [fd], [], min(remaining, 0.05))[1]:
                continue
            try:
                n = os.write(fd, chunk)
            except (BlockingIOError, InterruptedError):
                continue
            if n <= 0:
                raise IOError('USB bulk short write')
            return n

    return write


def write_all(fd, data, deadline=None, timeout=4.0, between=None):
    """Write all of data in capped chunks before the deadline."""
    write = writer(fd, deadline=deadline, timeout=timeout, between=between)
    view = memoryview(data)
    total = 0
    while view:
        n = write(view)
        total += n
        view = view[n:]
    return total

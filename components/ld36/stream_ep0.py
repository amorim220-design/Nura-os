"""Offline FunctionFS v2 binary layout, without any real USB backend."""
import struct
from aoa import AOA, SETUP, GET_PROTOCOL, SEND_STRING, START, Stall

EVENT = struct.Struct("<8sB3x")
FUNCTIONFS_SETUP = 4

def descriptors():
    # Only the lab's simulated post-switch interface. No SuperSpeed.
    def speed(size):
        interface = bytes.fromhex("09 04 00 00 02 ff ff 00 00")
        return interface + b''.join(struct.pack("<BBBBHB",7,5,ep,2,size,0)
                                     for ep in (0x81,0x02))
    body = speed(64) + speed(512)
    return struct.pack("<5I",3,20+len(body),0xc3,3,3) + body

class ControlLab:
    """Model explicit status completion before allowing simulated bulk."""
    def __init__(self):
        self._a = AOA()
        self._pending = None

    def _abort(self, msg):
        self._a.disconnect()
        self._pending = None
        raise Stall(msg)

    def setup(self,event):
        if len(event)!=EVENT.size or self._pending is not None:
            self._abort("out of order event")
        setup, kind = EVENT.unpack(event)
        if kind!=FUNCTIONFS_SETUP:
            self._abort("expected SETUP")
        direction,req,value,index,size = SETUP.unpack(setup)
        if direction==0xc0 and req==GET_PROTOCOL:
            payload = self._a.control(setup)
            self._pending=(setup,len(payload))
            return "write",payload
        if (direction!=0x40 or value or
            not ((req==SEND_STRING and index<=5 and 1<=size<=256)
                 or (req==START and not index and not size))):
            self._abort("unsupported SETUP")
        self._pending=(setup,None)
        return "read",size

    def complete(self,result):
        if self._pending is None:
            self._abort("no pending operation")
        setup,written = self._pending
        self._pending=None
        if written is not None:
            if type(result) is not int or result!=written:
                self._abort("short IN transfer")
        else:
            self._a.control(setup,result)

    def reenumerate(self,*args,**kw):
        if self._pending is not None:
            self._abort("unfinished EP0 status")
        self._a.confirm_reenumeration(*args,**kw)
        return self._a

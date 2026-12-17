"""LD36 receiver-side AUTH reference implementation (A7, ponta a ponta).

This is the half that was missing: what the receiver/adapter firmware
must do to answer the NurArm AUTH challenge, written as runnable
reference code + provisioning bundle so it can be ported to the
firmware/app and tested without the physical adapter.

Wire contract (must match auth.py / mirror.py exactly):
* After the MSG_SYNC ack, NurArm sends one AUTH packet:
  header <I4sII (size, b"AUTH", session_magic, 0) + payload
  DOMAIN(14) || nonce(16) || receiver_id(utf-8).
* The receiver answers one AUTH packet: same header shape echoing
  session_magic + HMAC-SHA256(secret, DOMAIN || receiver_id ||
  nonce || session_magic as u32 little-endian). 32 bytes payload.
* One attempt per session; a wrong answer closes the session.
  STAR before a valid answer is refused by NurArm.

Provisioning: `auth.py pair <id>` on the NurArm creates the secret.
`receiver_auth.py export` turns that pairing file into a bundle JSON
(format, receiver_id, secret, fingerprint, checksum) to carry to the
receiver; `import` validates checksum+fingerprint and stores it 0600
on the receiver side. The bundle contains the secret: treat it like a
password, transfer it out-of-band, delete it after import. Rotation on
the NurArm invalidates every previously exported bundle.
"""
import hashlib
import hmac
import json
import os
import struct
from pathlib import Path

import auth as ld36_auth

HEADER = struct.Struct("<I4sII")
BUNDLE_FORMAT = "nurarm-ld36-pairing/1"
DEFAULT_RECEIVER_PATH = "/var/lib/nura/ld36-receiver.json"


class ReceiverAuthError(ValueError):
    pass


def _checksum(receiver_id, secret_hex):
    msg = (BUNDLE_FORMAT + "\n" + receiver_id + "\n" + secret_hex).encode()
    return hashlib.sha256(msg).hexdigest()


def export_bundle(pairing_path=None):
    """Bundle dict from the NurArm pairing file (contains the secret)."""
    receiver_id, secret = ld36_auth.load(pairing_path)
    secret_hex = secret.hex()
    return {
        "format": BUNDLE_FORMAT,
        "receiver_id": receiver_id,
        "secret": secret_hex,
        "fingerprint": ld36_auth.fingerprint(secret),
        "checksum": _checksum(receiver_id, secret_hex),
    }


def validate_bundle(bundle):
    """Return (receiver_id, secret bytes) or raise ReceiverAuthError."""
    try:
        if bundle["format"] != BUNDLE_FORMAT:
            raise ReceiverAuthError("bundle format")
        receiver_id = str(bundle["receiver_id"])
        secret_hex = str(bundle["secret"])
        secret = bytes.fromhex(secret_hex)
    except (KeyError, TypeError, ValueError) as exc:
        raise ReceiverAuthError(f"bundle invalido: {exc}") from exc
    if not receiver_id or len(receiver_id) > 64:
        raise ReceiverAuthError("receiver id")
    if len(secret) != ld36_auth.SECRET_LEN:
        raise ReceiverAuthError("secret length")
    if not hmac.compare_digest(str(bundle.get("checksum", "")),
                               _checksum(receiver_id, secret_hex)):
        raise ReceiverAuthError("bundle checksum (adulterado ou truncado)")
    if bundle.get("fingerprint") != ld36_auth.fingerprint(secret):
        raise ReceiverAuthError("bundle fingerprint")
    return receiver_id, secret


def import_bundle(bundle, path=None):
    """Validate and store the receiver-side pairing, 0600. Returns id."""
    receiver_id, secret = validate_bundle(bundle)
    path = Path(path or os.environ.get("LD36_RECEIVER_FILE")
                or DEFAULT_RECEIVER_PATH)
    ld36_auth._write(path, {
        "receiver_id": receiver_id,
        "secret": secret.hex(),
        "version": 1,
    })
    return receiver_id


def load_receiver(path=None):
    path = Path(path or os.environ.get("LD36_RECEIVER_FILE")
                or DEFAULT_RECEIVER_PATH)
    try:
        return ld36_auth.load(path)
    except ld36_auth.AuthError as exc:
        raise ReceiverAuthError(str(exc)) from exc


def parse_challenge(packet):
    """AUTH challenge packet -> (session_magic, nonce, receiver_id)."""
    if not isinstance(packet, (bytes, bytearray, memoryview)):
        raise ReceiverAuthError("challenge must be bytes-like")
    packet = bytes(packet)
    if len(packet) < HEADER.size:
        raise ReceiverAuthError("challenge curto")
    size, channel, magic, _value = HEADER.unpack_from(packet)
    if channel != b"AUTH" or size != len(packet):
        raise ReceiverAuthError("nao e um pacote AUTH integro")
    payload = packet[HEADER.size:]
    head = len(ld36_auth.DOMAIN) + ld36_auth.NONCE_LEN
    if len(payload) <= head or not payload.startswith(ld36_auth.DOMAIN):
        raise ReceiverAuthError("challenge sem dominio/nonce/receiver-id")
    nonce = payload[len(ld36_auth.DOMAIN):head]
    try:
        receiver_id = payload[head:].decode()
    except UnicodeDecodeError as exc:
        raise ReceiverAuthError("receiver-id nao e utf-8") from exc
    if not receiver_id or len(receiver_id) > 64:
        raise ReceiverAuthError("receiver id")
    return magic, nonce, receiver_id


def answer_packet(packet, receiver_id, secret):
    """Challenge packet -> AUTH answer packet for the provisioned id.

    Refuses (raises) when the challenge names a different receiver:
    answering for another id would only burn the session's one attempt.
    """
    magic, nonce, challenged_id = parse_challenge(packet)
    if challenged_id != receiver_id:
        raise ReceiverAuthError(
            f"challenge para {challenged_id!r}, receptor e {receiver_id!r}")
    payload = ld36_auth.answer(secret, receiver_id, nonce, magic)
    return HEADER.pack(HEADER.size + len(payload), b"AUTH", magic, 0) + payload


class Receiver:
    """Stateful reference receiver: provision once, answer per session."""

    def __init__(self, receiver_id, secret):
        if len(secret) != ld36_auth.SECRET_LEN:
            raise ReceiverAuthError("secret length")
        self.receiver_id = receiver_id
        self._secret = secret

    @classmethod
    def from_bundle(cls, bundle):
        return cls(*validate_bundle(bundle))

    @classmethod
    def from_store(cls, path=None):
        return cls(*load_receiver(path))

    @property
    def fingerprint(self):
        return ld36_auth.fingerprint(self._secret)

    def answer(self, packet):
        return answer_packet(packet, self.receiver_id, self._secret)


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "export":
        # stdout carries the secret: redirect to a file, never share.
        print(json.dumps(export_bundle()))
    elif cmd == "import" and len(sys.argv) == 3:
        bundle = json.loads(Path(sys.argv[2]).read_text())
        rid = import_bundle(bundle)
        print("provisionado", rid)
    elif cmd == "status":
        try:
            recv = Receiver.from_store()
            print("provisionado", recv.receiver_id,
                  "fingerprint", recv.fingerprint)
        except ReceiverAuthError as exc:
            print("sem provisionamento:", exc)
    elif cmd == "answer" and len(sys.argv) == 3:
        # Firmware bring-up: hex challenge in, hex answer out.
        print(Receiver.from_store().answer(bytes.fromhex(sys.argv[2])).hex())
    else:
        raise SystemExit("export | import <bundle.json> | status | "
                         "answer <challenge-hex>")

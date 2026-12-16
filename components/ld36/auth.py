"""LD36 receiver authentication (A7): pairing + challenge-response.

Design
------
The AOA identity strings are constant and public, so any host that
replicates AOA/Mirror could receive the screen and audio.  This module
adds an opt-in pairing layer on the NURA side:

* Pairing: a 32-byte secret is generated on the device and stored in a
  0600 JSON file (default /var/lib/nura/ld36-pairing.json, override with
  LD36_PAIRING_FILE) together with a receiver id.  The same secret must
  be provisioned into the receiver/adapter firmware; the current LD36
  adapter does NOT implement this yet, so end-to-end authentication
  depends on that firmware support (see README).
* Challenge-response: after the Mirror MSG_SYNC ack and before STAR,
  NURA sends a fresh 16-byte nonce in an AUTH packet.  The receiver
  answers HMAC-SHA256(secret, b"NURA-LD36-AUTH1" || receiver_id ||
  nonce || session_magic).  Verification is constant-time, the nonce
  is single-use, and a new session always gets a new nonce, so a
  captured answer cannot be replayed.
* Video/audio packet formats are unchanged; authentication only gates
  the transition to the STAR/streaming phases.
* Rotation replaces the secret (old answers stop working); revocation
  deletes the pairing, after which required mode refuses every
  receiver.

Policy (LD36_AUTH): "required" enforces pairing, "compat" keeps the
legacy unauthenticated flow with a loud warning (explicit opt-in for
adapters without firmware support), "off" disables silently for lab
trials.  The default in trial_ep0 is "compat" until the adapter
supports AUTH; Mirror itself only enforces when given an authenticator.
"""
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

DOMAIN = b"NURA-LD36-AUTH1"
NONCE_LEN = 16
SECRET_LEN = 32
DEFAULT_PATH = "/var/lib/nura/ld36-pairing.json"


class AuthError(ValueError):
    pass


def pairing_path(env=None):
    env = os.environ if env is None else env
    return Path(env.get("LD36_PAIRING_FILE") or DEFAULT_PATH)


def _write(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(record).encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def pair(receiver_id, path=None, secret=None):
    """Create/replace a pairing. Returns the record (secret hex inside)."""
    if not receiver_id or len(receiver_id) > 64:
        raise AuthError("receiver id")
    path = pairing_path() if path is None else Path(path)
    record = {
        "receiver_id": receiver_id,
        "secret": (secret or secrets.token_bytes(SECRET_LEN)).hex(),
        "created": int(time.time()),
        "version": 1,
    }
    if len(bytes.fromhex(record["secret"])) != SECRET_LEN:
        raise AuthError("secret length")
    _write(path, record)
    return record


def load(path=None):
    path = pairing_path() if path is None else Path(path)
    try:
        record = json.loads(path.read_text())
        secret = bytes.fromhex(record["secret"])
        receiver_id = str(record["receiver_id"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AuthError(f"pairing unreadable: {exc}") from exc
    if len(secret) != SECRET_LEN or not receiver_id:
        raise AuthError("pairing invalid")
    return receiver_id, secret


def rotate(path=None):
    receiver_id, _ = load(path)
    return pair(receiver_id, path)


def revoke(path=None):
    path = pairing_path() if path is None else Path(path)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def fingerprint(secret):
    return hashlib.sha256(secret).hexdigest()[:16]


def answer(secret, receiver_id, nonce, magic):
    msg = DOMAIN + receiver_id.encode() + nonce + int(magic).to_bytes(4, "little")
    return hmac.new(secret, msg, hashlib.sha256).digest()


class Authenticator:
    """One per Mirror session; issues one challenge, verifies once."""

    def __init__(self, receiver_id, secret, nonce=None):
        self.receiver_id = receiver_id
        self._secret = secret
        self.nonce = nonce or secrets.token_bytes(NONCE_LEN)
        if len(self.nonce) != NONCE_LEN:
            raise AuthError("nonce length")
        self.done = False

    @classmethod
    def from_pairing(cls, path=None):
        receiver_id, secret = load(path)
        return cls(receiver_id, secret)

    def challenge_payload(self):
        return DOMAIN + self.nonce + self.receiver_id.encode()

    def verify(self, payload, magic):
        if self.done:
            raise AuthError("challenge already used")
        self.done = True  # single attempt, win or lose: no oracle retries
        expected = answer(self._secret, self.receiver_id, self.nonce, magic)
        if not isinstance(payload, bytes) or not hmac.compare_digest(payload, expected):
            raise AuthError("receiver not paired or bad answer")
        return True


def policy(env=None):
    """Return (mode, authenticator_or_None, warning_or_None)."""
    env = os.environ if env is None else env
    mode = (env.get("LD36_AUTH") or "compat").lower()
    if mode == "off":
        return mode, None, None
    if mode == "compat":
        return mode, None, ("LD36_AUTH=compat: receptor NAO autenticado "
                             "(adaptador sem suporte a AUTH); tela/audio "
                             "vao para qualquer host AOA/Mirror")
    if mode == "required":
        return mode, Authenticator.from_pairing(pairing_path(env)), None
    raise AuthError(f"LD36_AUTH invalido: {mode!r} (required|compat|off)")


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "pair" and len(sys.argv) == 3:
        rec = pair(sys.argv[2])
        print("pareado", rec["receiver_id"],
              "fingerprint", fingerprint(bytes.fromhex(rec["secret"])))
        print("segredo (provisione no receptor, nao compartilhe):", rec["secret"])
    elif cmd == "rotate":
        rec = rotate()
        print("rotacionado", rec["receiver_id"],
              "fingerprint", fingerprint(bytes.fromhex(rec["secret"])))
        print("segredo novo:", rec["secret"])
    elif cmd == "revoke":
        print("revogado" if revoke() else "sem pareamento")
    elif cmd == "status":
        try:
            rid, secret = load()
            print("pareado", rid, "fingerprint", fingerprint(secret))
        except AuthError as exc:
            print("sem pareamento:", exc)
    else:
        raise SystemExit("pair <receiver-id> | rotate | revoke | status")

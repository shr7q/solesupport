"""Synthetic demo verification codes.

Each demo profile has a 6-digit code derived from APP_SECRET, so no raw code is committed to git
and codes change when the secret rotates. Only a salted scrypt hash is stored in the database.
Phase 3 shows the code in a clearly labelled demo dialog and checks it with `verify_code`.
"""

from __future__ import annotations

import hashlib
import hmac


def demo_code(demo_key: str, app_secret: str) -> str:
    digest = hmac.new(app_secret.encode(), f"demo-verify:{demo_key}".encode(), hashlib.sha256)
    return f"{int.from_bytes(digest.digest()[:8], 'big') % 1_000_000:06d}"


def hash_code(customer_id: str, code: str) -> str:
    salt = f"solesupport-demo:{customer_id}".encode()
    h = hashlib.scrypt(code.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${h.hex()}"


def verify_code(customer_id: str, code: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_code(customer_id, code), stored_hash)

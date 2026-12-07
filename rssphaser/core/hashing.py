"""The one digest the application computes: SHA-256, written as hex."""

import hashlib


def sha256_hex(text: str) -> str:
    """SHA-256 hex digest of ``text`` in UTF-8; characters UTF-8 cannot encode become "?"."""
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()

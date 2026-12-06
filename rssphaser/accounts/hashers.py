from django.contrib.auth.hashers import BCryptPasswordHasher
from django.utils.encoding import force_bytes

BCRYPT_MAX_BYTES = 72


class V1BCryptPasswordHasher(BCryptPasswordHasher):
    """Verify v1 bcrypt hashes exactly as v1 did.

    v1 pins bcrypt 4.1.3, which silently ignores everything past the first 72 bytes of a
    password. bcrypt 5 raises ValueError instead, which would turn a long password into a
    server error at sign-in. Truncating the same way keeps imported hashes valid; Django
    re-hashes with PBKDF2 after the first successful sign-in.
    """

    algorithm = "bcrypt"

    def encode(self, password, salt):
        return super().encode(force_bytes(password)[:BCRYPT_MAX_BYTES], salt)

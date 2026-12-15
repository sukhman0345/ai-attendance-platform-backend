"""Password hashing with scrypt (Python standard library, memory-hard).

Stored format: scrypt$<n>$<r>$<p>$<salt b64>$<hash b64>. The parameters are kept
with each hash, so they can be raised later without breaking existing passwords.
"""

import base64
import hashlib
import hmac
import os
import re

N, R, P, KEY_LEN = 2**14, 8, 1, 32
MIN_LENGTH, MAX_LENGTH = 8, 128


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Pass `salt` only for reproducible seed data; normal use gets a random one."""
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=KEY_LEN)
    return f"scrypt${N}${R}${P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    try:
        scheme, n, r, p, salt, expected = (stored or "").split("$")
        if scheme != "scrypt":
            return False
        expected_bytes = base64.b64decode(expected)
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                                dklen=len(expected_bytes))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected_bytes)


# Verified against when the username does not exist, so a wrong username takes
# as long as a wrong password and the response time does not reveal which it was.
DUMMY_HASH = hash_password("not-a-real-password", salt=b"0" * 16)


def password_problem(password: str, username: str | None = None) -> str | None:
    """The reason a new password is not acceptable, or None."""
    if len(password) < MIN_LENGTH:
        return f"Password must be at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Password must be at most {MAX_LENGTH} characters."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Password must contain at least one letter and one number."
    if username and username.lower() in password.lower():
        return "Password must not contain the username."
    return None


def fingerprint(password_hash: str) -> str:
    """Short value that changes whenever the password changes. Put in tokens so a
    password change or reset signs out every existing session."""
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]

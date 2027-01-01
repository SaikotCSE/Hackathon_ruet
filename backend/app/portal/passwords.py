"""Password hashing with scrypt from the standard library."""

import asyncio
import hashlib
import hmac
import secrets

_COST = {"n": 2**14, "r": 8, "p": 1}


async def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${(await _scrypt(password, salt)).hex()}"


async def verify_password(password: str, stored: str | None) -> bool:
    """Takes the same time for an unknown user, so sign-in doesn't reveal who has an account."""
    salt_hex, _, digest_hex = (stored or "00$00").partition("$")
    digest = await _scrypt(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest, bytes.fromhex(digest_hex))


async def _scrypt(password: str, salt: bytes) -> bytes:
    """Runs in a thread: on a small server this is slow enough to hold up incoming events."""
    return await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=salt, **_COST)

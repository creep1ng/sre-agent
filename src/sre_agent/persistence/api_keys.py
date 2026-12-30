"""API-key material primitives owned by the persistence boundary."""

import asyncio
import hashlib
import hmac
import re
import secrets
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

# The contract allows 24..128 suffix characters: 28..132 characters including ``sre_``.
KEY_PATTERN = re.compile(r"sre_[A-Za-z0-9_-]{24,128}")
# ``sre_`` plus 12 URL-safe random characters retains 72 random prefix bits.
PREFIX_LENGTH = 16
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 64
# scrypt releases the GIL, so in a thread it leaves the event loop free. It has its own pool, not
# the default executor, and a small one: a running hash takes 16 MB and a whole core, so the bound
# is what a flood of wrong keys can take. On 4 CPUs, 4 threads verify only about 15% more keys per
# second than 2 and make the event loop wait for a core.
_SCRYPT_THREADS = ThreadPoolExecutor(2, thread_name_prefix="scrypt")


def generate_api_key() -> str:
    """Create key material suitable for a one-time issuance response."""
    return f"sre_{secrets.token_urlsafe(32)}"


def is_api_key(value: str) -> bool:
    return KEY_PATTERN.fullmatch(value) is not None


def api_key_prefix(value: str, *, length: int = PREFIX_LENGTH) -> str:
    return value[:length]


def candidate_prefixes(value: str) -> tuple[str, ...]:
    """Return every prefix length permitted by CredentialReference."""
    return tuple(value[:length] for length in range(4, PREFIX_LENGTH + 1))


def hash_api_key(value: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        value.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_api_key(value: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt, expected = encoded.split("$")
        if (algorithm, int(n), int(r), int(p)) != (
            "scrypt",
            _SCRYPT_N,
            _SCRYPT_R,
            _SCRYPT_P,
        ):
            return False
        actual = hashlib.scrypt(
            value.encode(),
            salt=bytes.fromhex(salt),
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=_DKLEN,
        )
        return hmac.compare_digest(actual.hex(), expected)
    except (ValueError, TypeError):
        return False


async def off_loop[T](function: Callable[..., T], *args: str) -> T:
    """Run a scrypt function of this module in its pool, without blocking the event loop."""
    return await asyncio.get_running_loop().run_in_executor(_SCRYPT_THREADS, function, *args)


class VerifiedKeys:
    """The key each credential last verified, as a tag, so scrypt runs once per key and process.

    It answers only "this key matches this stored hash", which stays true. Whether the credential
    is active, unexpired and of an active principal is read from the database on every request.
    A wrong key is never kept, so each attempt pays a full scrypt.

    The tag is an HMAC-SHA256 under a secret of this process, never the key. The cost: whoever
    dumps this process's memory gets the secret and the tags, and tests a guess in about 5 us
    instead of the 97 ms of scrypt. That is harmless for a generated key (256 random bits) and
    real for a guessable one, which an operator can still type into the environment.

    Used from the event loop only, so it needs no lock.
    """

    def __init__(self, limit: int = 1024) -> None:
        self._limit = limit
        self._secret = secrets.token_bytes(32)
        self._tags: OrderedDict[str, bytes] = OrderedDict()

    def _tag(self, credential_id: str, key_hash: str, key: str) -> bytes:
        parts = [part.encode() for part in (credential_id, key_hash, key)]
        # Each part follows its length, so no two triples give the same message.
        message = b"".join(len(part).to_bytes(4, "big") + part for part in parts)
        return hmac.digest(self._secret, message, "sha256")

    def matches(self, credential_id: str, key_hash: str, key: str) -> bool:
        tag = self._tags.get(credential_id)
        if tag is None or not hmac.compare_digest(tag, self._tag(credential_id, key_hash, key)):
            return False
        self._tags.move_to_end(credential_id)
        return True

    def remember(self, credential_id: str, key_hash: str, key: str) -> None:
        self._tags[credential_id] = self._tag(credential_id, key_hash, key)
        self._tags.move_to_end(credential_id)
        while len(self._tags) > self._limit:
            self._tags.popitem(last=False)


VERIFIED_KEYS = VerifiedKeys()

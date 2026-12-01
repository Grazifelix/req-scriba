"""Senhas e tokens, só com a biblioteca padrão.

Senhas usam scrypt com salt aleatório, no formato ``scrypt$n$r$p$salt$hash`` (salt e hash em hex): os
parâmetros ficam junto do hash para poderem aumentar no futuro sem invalidar as senhas antigas. Tokens de
sessão (e, no futuro, códigos enviados por e-mail) são gravados só como SHA-256.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32
TOKEN_BYTES = 32
ALGORITHM = "scrypt"


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024,
                          dklen=KEY_BYTES)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    key = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"{ALGORITHM}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Compara em tempo constante. Hash em formato desconhecido nunca confere."""
    try:
        algorithm, n, r, p, salt, key = stored.split("$")
        if algorithm != ALGORITHM:
            return False
        candidate = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, bytes.fromhex(key))


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

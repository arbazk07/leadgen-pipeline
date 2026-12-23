"""
Credential Encryption Utility
──────────────────────────────
SMTP passwords are encrypted at rest using Fernet symmetric encryption.
The encryption key is stored in the CREDENTIAL_ENCRYPTION_KEY environment variable.

Generate a key:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Add to .env:
    CREDENTIAL_ENCRYPTION_KEY=your_generated_key_here
"""

from __future__ import annotations

from functools import lru_cache
import os
import warnings

from cryptography.fernet import Fernet, InvalidToken


@lru_cache(maxsize=1)
def _get_cipher() -> Fernet:
    key = os.getenv("CREDENTIAL_ENCRYPTION_KEY")
    if not key:
        if os.getenv("ENVIRONMENT", "development").lower() == "production":
            raise RuntimeError(
                "CREDENTIAL_ENCRYPTION_KEY must be set when ENVIRONMENT=production"
            )
        warnings.warn(
            "CREDENTIAL_ENCRYPTION_KEY not set. Using ephemeral key — "
            "encrypted passwords will not survive restarts. Set this in .env for production.",
            stacklevel=3,
        )
        key = Fernet.generate_key().decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def reset_cipher_cache() -> None:
    """Clear cached Fernet instance (useful in tests or key rotation)."""
    _get_cipher.cache_clear()


def encrypt_password(plaintext: str) -> str:
    """Encrypt a plaintext password. Returns base64-encoded ciphertext."""
    return _get_cipher().encrypt(plaintext.encode()).decode()


def decrypt_password(ciphertext: str) -> str:
    """Decrypt a stored password. Raises ValueError on tamper/wrong key."""
    try:
        return _get_cipher().decrypt(ciphertext.encode()).decode()
    except InvalidToken as e:
        raise ValueError("Could not decrypt credential — wrong key or tampered data") from e


def is_encrypted(value: str) -> bool:
    """Heuristic check: Fernet tokens always start with 'gAAAAA'."""
    return bool(value) and value.startswith("gAAAAA")

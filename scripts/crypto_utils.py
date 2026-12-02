"""AES-256-GCM encryption/decryption compatible with browser Web Crypto API."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENVELOPE_VERSION = 1
ALGORITHM = "AES-256-GCM"
KDF_ITERATIONS = 200_000
SALT_BYTES = 16
IV_BYTES = 12
KEY_BYTES = 32


def _derive_key(password: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    if not password:
        raise ValueError("Password must not be empty.")
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
        dklen=KEY_BYTES,
    )


def encrypt_json(payload: Any, password: str, iterations: int = KDF_ITERATIONS) -> dict[str, Any]:
    """Serialize payload as compact UTF-8 JSON and encrypt with AES-256-GCM."""
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    salt = os.urandom(SALT_BYTES)
    iv = os.urandom(IV_BYTES)
    key = _derive_key(password, salt, iterations=iterations)
    ciphertext = AESGCM(key).encrypt(iv, plaintext, None)
    return {
        "v": ENVELOPE_VERSION,
        "alg": ALGORITHM,
        "iter": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_json(envelope: dict[str, Any], password: str) -> Any:
    """Decrypt an AES-256-GCM JSON envelope and return parsed Python object."""
    if not isinstance(envelope, dict):
        raise ValueError("Invalid encrypted envelope format.")
    if envelope.get("alg") != ALGORITHM:
        raise ValueError(f"Unsupported algorithm: {envelope.get('alg')}")
    iterations = int(envelope.get("iter", KDF_ITERATIONS))
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["ct"])
    key = _derive_key(password, salt, iterations=iterations)
    plaintext = AESGCM(key).decrypt(iv, ciphertext, None)
    return json.loads(plaintext.decode("utf-8"))


def write_encrypted_json(path: Path | str, payload: Any, password: str) -> None:
    """Write encrypted JSON envelope to disk."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    envelope = encrypt_json(payload, password)
    target.write_text(json.dumps(envelope, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def read_encrypted_json(path: Path | str, password: str) -> Any:
    """Read and decrypt an encrypted JSON envelope from disk."""
    target = Path(path)
    envelope = json.loads(target.read_text(encoding="utf-8"))
    return decrypt_json(envelope, password)

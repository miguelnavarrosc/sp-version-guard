"""Cifrado autenticado (Fernet AES-128-CBC + HMAC-SHA256) para credenciales en reposo."""
import base64
import hashlib
import os
from pathlib import Path
from cryptography.fernet import Fernet
from config.settings import CONFIG_DIR

MASTER_KEY_FILE = CONFIG_DIR / ".master.key"
ENC_PREFIX = "enc:"


def _get_fernet() -> Fernet:
    env_key = (os.environ.get("SP_SYSTEM_MASTER_KEY") or "").strip()
    if env_key:
        digest = hashlib.sha256(env_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    MASTER_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    if MASTER_KEY_FILE.exists():
        key_bytes = MASTER_KEY_FILE.read_bytes().strip()
    else:
        key_bytes = Fernet.generate_key()
        MASTER_KEY_FILE.write_bytes(key_bytes)
    return Fernet(key_bytes)


def encrypt_value(plaintext: str) -> str:
    """Cifra un texto plano devolviendo el prefijo 'enc:'."""
    if not plaintext:
        return ""
    if plaintext.startswith(ENC_PREFIX):
        return plaintext
    token = _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_value(stored: str) -> str:
    """Descifra un valor con prefijo 'enc:'. Si es texto plano legado, lo devuelve tal cual."""
    if not stored:
        return ""
    if not stored.startswith(ENC_PREFIX):
        return stored
    token = stored[len(ENC_PREFIX):].encode("ascii")
    return _get_fernet().decrypt(token).decode("utf-8")

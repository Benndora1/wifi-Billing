import base64
import binascii
import os
from dataclasses import dataclass
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class CredentialEncryptionError(Exception):
    """Raised when credential encryption or authenticated decryption fails."""


@dataclass(frozen=True, slots=True)
class EncryptedSecret:
    ciphertext: bytes
    nonce: bytes
    key_version: int


def _decode_aes256_key(encoded_key: str) -> bytes:
    try:
        key_bytes = base64.urlsafe_b64decode(encoded_key.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise CredentialEncryptionError(
            "CREDENTIAL_ENCRYPTION_KEY must be valid URL-safe base64."
        ) from exc

    if len(key_bytes) != 32:
        raise CredentialEncryptionError(
            f"CREDENTIAL_ENCRYPTION_KEY must decode to exactly 32 bytes (AES-256), "
            f"got {len(key_bytes)} bytes."
        )
    return key_bytes


def build_credential_aad(
    *,
    tenant_id: UUID,
    router_id: UUID,
    credential_type: str,
    key_version: int,
) -> bytes:
    """Bind ciphertext cryptographically to tenant, router, credential type, and key version."""
    return f"{tenant_id}:{router_id}:{credential_type}:{key_version}".encode()


def build_alert_channel_aad(
    *,
    channel_id: UUID,
    scope: str,
    tenant_id: UUID | None,
    secret_purpose: str,
    key_version: int,
) -> bytes:
    """Bind alert channel secret ciphertext to channel, scope, tenant/platform, purpose, and key."""
    if scope == "PLATFORM":
        if tenant_id is not None:
            raise CredentialEncryptionError("PLATFORM alert channel AAD requires tenant_id=None.")
        owner_part = "PLATFORM"
    elif scope == "TENANT":
        if tenant_id is None:
            raise CredentialEncryptionError("TENANT alert channel AAD requires a tenant_id.")
        owner_part = str(tenant_id)
    else:
        raise CredentialEncryptionError(f"Unsupported alert channel scope for AAD: {scope!r}")

    clean_purpose = secret_purpose.strip()
    if not clean_purpose:
        raise CredentialEncryptionError("secret_purpose cannot be empty.")
    if key_version < 1:
        raise CredentialEncryptionError("key_version must be >= 1.")
    return f"alert_channel:{channel_id}:{scope}:{owner_part}:{clean_purpose}:{key_version}".encode()


def encrypt_secret(
    plaintext: str,
    *,
    encoded_key: str,
    key_version: int,
    aad: bytes,
) -> EncryptedSecret:
    if not plaintext:
        raise CredentialEncryptionError("Secret plaintext cannot be empty.")

    key = _decode_aes256_key(encoded_key)
    nonce = os.urandom(12)  # 96-bit NIST-recommended GCM nonce
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad)
    return EncryptedSecret(ciphertext=ciphertext, nonce=nonce, key_version=key_version)


def decrypt_secret(
    *,
    ciphertext: bytes,
    nonce: bytes,
    encoded_key: str,
    aad: bytes,
) -> str:
    key = _decode_aes256_key(encoded_key)
    aesgcm = AESGCM(key)
    try:
        plaintext_bytes = aesgcm.decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise CredentialEncryptionError(
            "Authenticated decryption failed: invalid key, corrupted ciphertext, or AAD mismatch."
        ) from exc
    return plaintext_bytes.decode("utf-8")

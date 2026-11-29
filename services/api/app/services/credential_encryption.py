import base64
import hashlib
import json
import os
import uuid
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_VERSION = 1
ENVELOPE_VERSION = 1
NONCE_BYTES = 12
_KEY_DOMAIN = b"cloudway/cloud-credential/aes-gcm/v1\x00"
_AAD_DOMAIN = b"cloudway/cloud-credential/aad/v1\x00"


class CredentialDecryptionError(Exception):
    """The encrypted credential cannot be authenticated or decoded."""


@dataclass(frozen=True)
class CredentialContext:
    cloud_account_id: uuid.UUID
    provider: str
    credential_type: str

    def aad(self) -> bytes:
        values = (
            str(self.cloud_account_id),
            self.provider.strip().lower(),
            self.credential_type.strip().lower(),
        )
        return _AAD_DOMAIN + b"\x00".join(value.encode("utf-8") for value in values)


def derive_development_key(app_secret_key: str) -> bytes:
    """Derive the fixed POC key; production must replace this with KMS envelope encryption."""
    return hashlib.sha256(_KEY_DOMAIN + app_secret_key.encode("utf-8")).digest()


class CredentialEncryptionService:
    def __init__(self, app_secret_key: str) -> None:
        self._cipher = AESGCM(derive_development_key(app_secret_key))

    def encrypt(self, plaintext: str, context: CredentialContext) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = self._cipher.encrypt(nonce, plaintext.encode("utf-8"), context.aad())
        envelope = {
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            "key_version": KEY_VERSION,
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "version": ENVELOPE_VERSION,
        }
        return json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("ascii")

    def decrypt(self, envelope_bytes: bytes, context: CredentialContext) -> str:
        try:
            envelope = json.loads(envelope_bytes)
            if (
                not isinstance(envelope, dict)
                or envelope.get("version") != ENVELOPE_VERSION
                or envelope.get("key_version") != KEY_VERSION
            ):
                raise CredentialDecryptionError("Unsupported credential envelope")
            nonce = base64.b64decode(envelope["nonce"], validate=True)
            ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
            if len(nonce) != NONCE_BYTES:
                raise CredentialDecryptionError("Invalid credential envelope")
            plaintext = self._cipher.decrypt(nonce, ciphertext, context.aad())
            return plaintext.decode("utf-8")
        except CredentialDecryptionError:
            raise
        except (InvalidTag, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CredentialDecryptionError("Credential authentication failed") from exc

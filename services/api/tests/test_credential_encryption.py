import json
import uuid

import pytest

from app.services.credential_encryption import (
    CredentialContext,
    CredentialDecryptionError,
    CredentialEncryptionService,
)

SECRET = "unit-test-application-secret-at-least-32-characters"  # noqa: S105


def test_credential_round_trip_uses_versioned_random_envelope() -> None:
    service = CredentialEncryptionService(SECRET)
    context = CredentialContext(uuid.uuid4(), "mega", "session")

    first = service.encrypt("opaque-session-value", context)
    second = service.encrypt("opaque-session-value", context)

    assert first != second
    assert service.decrypt(first, context) == "opaque-session-value"
    envelope = json.loads(first)
    assert envelope["version"] == 1
    assert envelope["key_version"] == 1
    assert b"opaque-session-value" not in first


def test_tampered_ciphertext_is_rejected() -> None:
    service = CredentialEncryptionService(SECRET)
    context = CredentialContext(uuid.uuid4(), "mega", "session")
    envelope = bytearray(service.encrypt("opaque-session-value", context))
    envelope[-3] = ord("A") if envelope[-3] != ord("A") else ord("B")

    with pytest.raises(CredentialDecryptionError):
        service.decrypt(bytes(envelope), context)


def test_wrong_cloud_account_aad_is_rejected() -> None:
    service = CredentialEncryptionService(SECRET)
    original = CredentialContext(uuid.uuid4(), "mega", "session")
    wrong_account = CredentialContext(uuid.uuid4(), "mega", "session")
    encrypted = service.encrypt("opaque-session-value", original)

    with pytest.raises(CredentialDecryptionError):
        service.decrypt(encrypted, wrong_account)

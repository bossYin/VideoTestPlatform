from __future__ import annotations

import jwt

from app.core.config import settings
from app.core.crypto import decrypt, encrypt, mask
from app.core.security import (
    create_token,
    decode_token,
    hash_password,
    new_id,
    verify_password,
)


def test_api_key_encrypt_roundtrip_and_ciphertext_hides_plaintext():
    secret = "sk-live-abcdef123456"  # gitleaks:allow  测试假值
    token = encrypt(secret)
    assert secret not in token
    assert decrypt(token) == secret


def test_decrypt_tolerates_empty_and_tampered_values():
    assert decrypt(None) == ""
    assert decrypt("") == ""
    assert decrypt("not-a-fernet-token") == ""


def test_mask_only_reveals_last_four_chars():
    assert mask("sk-live-abcdef123456") == "3456"
    assert mask("abc") == "****"
    assert mask("") == ""


def test_password_hash_verify():
    hashed = hash_password("correct horse")
    assert hashed != "correct horse"
    assert verify_password(hashed, "correct horse")
    assert not verify_password(hashed, "wrong")
    assert not verify_password("not-a-hash", "whatever")


def test_session_token_roundtrip():
    assert decode_token(create_token(42)) == 42


def test_session_token_rejects_forged_signature_and_garbage():
    forged = jwt.encode({"sub": "1"}, "some-other-secret-0123456789abcdef", algorithm="HS256")
    assert decode_token(forged) is None
    assert decode_token("garbage") is None
    no_sub = jwt.encode({"x": 1}, settings.app_secret, algorithm="HS256")
    assert decode_token(no_sub) is None


def test_new_id_is_prefixed_and_unique():
    ids = {new_id("j") for _ in range(200)}
    assert len(ids) == 200
    assert all(i.startswith("j_") for i in ids)

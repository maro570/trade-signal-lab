import base64
import hashlib
import json

from cryptography.fernet import Fernet

import exness_profiles


def _fernet(secret):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def test_legacy_profile_ciphertext_migrates_to_dedicated_key(tmp_path, monkeypatch):
    legacy_key = "legacy-app-config-secret-" + "l" * 40
    dedicated_key = "dedicated-exness-secret-" + "e" * 40
    env_path = tmp_path / "exness_profiles.env"
    payload = {
        "demo": {
            "api_key": "demo-api-key",
            "private_key": "demo-private-key",
            "account_id": "123456",
            "gateway": "https://api.exness.com",
        }
    }
    legacy_ciphertext = _fernet(legacy_key).encrypt(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode("ascii")
    env_path.write_text(f"EXN_PROFILES_ENCRYPTED={legacy_ciphertext}\n", encoding="utf-8")

    monkeypatch.setenv("APP_CONFIG_TOKEN", legacy_key)
    monkeypatch.setenv("TSL_EXNESS_CREDENTIALS_KEY", dedicated_key)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(env_path))
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)

    # Old encrypted data remains readable even after the new key is configured.
    assert exness_profiles.get_profile("demo") == payload["demo"]

    # A normal save performs the migration by writing with the dedicated key.
    exness_profiles.save_profile(
        "real", "real-api-key", "real-private-key", "654321", "https://api.exness.com"
    )
    stored = env_path.read_text(encoding="utf-8").split("=", 1)[1].strip()
    assert _fernet(dedicated_key).decrypt(stored.encode()).decode()
    assert exness_profiles.get_profile("demo") == payload["demo"]
    assert exness_profiles.get_profile("real")["account_id"] == "654321"

    # Once migrated, the dedicated key alone is sufficient.
    monkeypatch.delenv("APP_CONFIG_TOKEN")
    assert exness_profiles.get_profile("demo") == payload["demo"]
    assert exness_profiles.get_profile("real")["account_id"] == "654321"

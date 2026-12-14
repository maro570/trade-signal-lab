import base64
import hashlib
import json

from cryptography.fernet import Fernet

import exness_profiles


def _legacy_fernet(secret):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def test_legacy_bundle_migrates_to_independent_demo_and_real_files(tmp_path, monkeypatch):
    legacy_key = "legacy-app-config-secret-" + "l" * 40
    dedicated_key = "dedicated-exness-secret-" + "e" * 40
    env_path = tmp_path / "exness_profiles.env"
    profile_dir = tmp_path / "isolated"
    demo = {
        "api_key": "demo-api-key", "private_key": "demo-private-key",
        "account_id": "123456", "gateway": "https://api.exness.com",
    }
    legacy_ciphertext = _legacy_fernet(legacy_key).encrypt(
        json.dumps({"demo": demo}, separators=(",", ":")).encode()
    ).decode("ascii")
    env_path.write_text(f"EXN_PROFILES_ENCRYPTED={legacy_ciphertext}\\n", encoding="utf-8")

    monkeypatch.setenv("APP_CONFIG_TOKEN", legacy_key)
    monkeypatch.setenv("TSL_EXNESS_CREDENTIALS_KEY", dedicated_key)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(env_path))
    monkeypatch.setenv("TSL_EXNESS_PROFILE_DIR", str(profile_dir))
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)

    assert exness_profiles.get_profile("demo") == demo
    exness_profiles.save_profile(
        "real", "real-api-key", "real-private-key", "654321", "https://api.exness.com"
    )

    demo_file = profile_dir / "demo.enc"
    real_file = profile_dir / "real.enc"
    assert demo_file.exists() and real_file.exists()
    demo_ciphertext = demo_file.read_bytes()
    real_ciphertext = real_file.read_bytes()
    assert demo_ciphertext != real_ciphertext
    assert exness_profiles._profile_fernet("demo").decrypt(demo_ciphertext)
    assert exness_profiles._profile_fernet("real").decrypt(real_ciphertext)
    assert exness_profiles._profile_fernet("demo")._signing_key != exness_profiles._profile_fernet("real")._signing_key

    # The legacy bundle remains as a recovery copy; new reads prefer isolated files.
    assert "EXN_PROFILES_ENCRYPTED=" in env_path.read_text(encoding="utf-8")
    assert exness_profiles.get_profile("demo") == demo
    assert exness_profiles.get_profile("real")["account_id"] == "654321"

    monkeypatch.delenv("APP_CONFIG_TOKEN")
    assert exness_profiles.get_profile("demo") == demo
    assert exness_profiles.get_profile("real")["account_id"] == "654321"


def test_demo_profile_remains_readable_if_real_file_is_corrupt(tmp_path, monkeypatch):
    key = "dedicated-exness-secret-" + "k" * 40
    monkeypatch.setenv("TSL_EXNESS_CREDENTIALS_KEY", key)
    monkeypatch.delenv("APP_CONFIG_TOKEN", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILE_DIR", str(tmp_path))
    demo = {"api_key": "d", "private_key": "d", "account_id": "111", "gateway": "https://api.exness.com"}
    exness_profiles._write_profile("demo", demo)
    (tmp_path / "real.enc").write_bytes(b"corrupt")
    assert exness_profiles.get_profile("demo") == demo
    assert exness_profiles.profile_status()["real"]["error"] == "decrypt_failed"

"""Encrypted, account-isolated Exness credential profiles with legacy migration."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

VALID_MODES = {"demo", "real"}
ENV_NAME = "EXN_PROFILES_ENCRYPTED"


def _master_secret() -> str:
    dedicated = os.getenv("TSL_EXNESS_CREDENTIALS_KEY", "").strip()
    if len(dedicated) >= 32:
        return dedicated
    legacy = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(legacy) >= 32:
        return legacy
    raise ValueError("No Exness credentials encryption key is configured (TSL_EXNESS_CREDENTIALS_KEY or legacy APP_CONFIG_TOKEN)")


def _fernet_for_secret(secret: str) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def _profile_fernet_candidates(mode: str) -> list[Fernet]:
    """Try the dedicated key first, then the legacy key for safe key rotation."""
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    secrets = []
    for name in ("TSL_EXNESS_CREDENTIALS_KEY", "APP_CONFIG_TOKEN"):
        secret = os.getenv(name, "").strip()
        if len(secret) >= 32 and secret not in secrets:
            secrets.append(secret)
    if not secrets:
        raise ValueError("No Exness credentials encryption key is configured (TSL_EXNESS_CREDENTIALS_KEY or legacy APP_CONFIG_TOKEN)")
    candidates = []
    for secret in secrets:
        derived = hmac.new(
            secret.encode("utf-8"),
            f"trade-signal-lab:exness-profile:{mode}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        candidate = Fernet(base64.urlsafe_b64encode(derived))
        if all(candidate._signing_key != existing._signing_key for existing in candidates):
            candidates.append(candidate)
    return candidates


def _profile_fernet(mode: str) -> Fernet:
    """Use the dedicated account key for all new writes."""
    return _profile_fernet_candidates(mode)[0]


def _legacy_fernet_candidates() -> list[Fernet]:
    candidates = []
    for name in ("TSL_EXNESS_CREDENTIALS_KEY", "APP_CONFIG_TOKEN"):
        secret = os.getenv(name, "").strip()
        if len(secret) >= 32:
            candidate = _fernet_for_secret(secret)
            if all(candidate._signing_key != existing._signing_key for existing in candidates):
                candidates.append(candidate)
    return candidates


def _env_path() -> Path:
    configured = os.getenv("TSL_EXNESS_PROFILES_ENV_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = os.getenv("TSL_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "exness_profiles.env"
    return Path(__file__).with_name(".env")


def _profile_dir() -> Path:
    configured = os.getenv("TSL_EXNESS_PROFILE_DIR", "").strip()
    if configured:
        return Path(configured)
    data_dir = os.getenv("TSL_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "exness_profiles"
    legacy_path = os.getenv("TSL_EXNESS_PROFILES_ENV_PATH", "").strip()
    if legacy_path:
        return Path(legacy_path).parent / "exness_profiles"
    return Path(__file__).with_name(".exness_profiles")


def _profile_path(mode: str) -> Path:
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    return _profile_dir() / f"{mode}.enc"


def _read_legacy_profiles() -> dict:
    encrypted = ""
    paths = [_env_path()]
    legacy_path = Path(__file__).with_name(".env")
    if legacy_path != paths[0]:
        paths.append(legacy_path)
    for path in paths:
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith(ENV_NAME + "="):
                    encrypted = line.split("=", 1)[1].strip()
                    break
        except OSError:
            continue
        if encrypted:
            break
    encrypted = encrypted or os.getenv(ENV_NAME, "").strip()
    if not encrypted:
        return {}

    last_error = None
    for fernet in _legacy_fernet_candidates():
        try:
            value = json.loads(fernet.decrypt(encrypted.encode("ascii")))
            if not isinstance(value, dict):
                raise ValueError("Saved Exness profiles have an invalid format")
            return value
        except (InvalidToken, ValueError, json.JSONDecodeError):
            last_error = True
    if last_error:
        raise ValueError("Saved Exness account profiles cannot be decrypted") from None
    raise ValueError("No Exness credentials encryption key is configured")


def _read_profile(mode: str, legacy_profiles: dict | None = None) -> dict | None:
    path = _profile_path(mode)
    if path.is_file():
        try:
            encrypted = path.read_bytes()
            last_error = None
            for fernet in _profile_fernet_candidates(mode):
                try:
                    value = json.loads(fernet.decrypt(encrypted))
                    break
                except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
                    last_error = exc
            else:
                raise ValueError(f"Saved Exness {mode} profile cannot be decrypted") from last_error
        except (OSError, ValueError):
            raise ValueError(f"Saved Exness {mode} profile cannot be decrypted") from None
        if not isinstance(value, dict):
            raise ValueError(f"Saved Exness {mode} profile has an invalid format")
        return value
    legacy = legacy_profiles if legacy_profiles is not None else _read_legacy_profiles()
    value = legacy.get(mode)
    return value if isinstance(value, dict) else None


def _read_profiles() -> dict:
    legacy = None
    profiles = {}
    for mode in ("demo", "real"):
        if not _profile_path(mode).is_file() and legacy is None:
            legacy = _read_legacy_profiles()
        profile = _read_profile(mode, legacy or {})
        if profile is not None:
            profiles[mode] = profile
    return profiles


def _atomic_write(path: Path, content: bytes, prefix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_profile(mode: str, profile: dict) -> None:
    path = _profile_path(mode)
    encrypted = _profile_fernet(mode).encrypt(
        json.dumps(profile, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    _atomic_write(path, encrypted, f".{mode}.")


def _write_legacy_bundle(profiles: dict) -> None:
    """Keep a single encrypted recovery bundle for older builds and disaster recovery."""
    encrypted = _fernet_for_secret(_master_secret()).encrypt(
        json.dumps(profiles, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    path = _env_path()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    updated = [line for line in lines if not line.startswith(ENV_NAME + "=")]
    updated.append(f"{ENV_NAME}={encrypted}")
    _atomic_write(path, ("\n".join(updated).rstrip() + "\n").encode("utf-8"), ".exness-profiles.")
    os.environ[ENV_NAME] = encrypted


def save_profile(mode: str, api_key: str, private_key: str, account_id: str, gateway: str) -> None:
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    profiles = _read_profiles()
    profiles[mode] = {
        "api_key": api_key,
        "private_key": private_key,
        "account_id": account_id,
        "gateway": gateway,
    }
    # Each account is atomic and has its own derived key. Legacy ciphertext is retained as backup.
    for profile_mode, profile in profiles.items():
        _write_profile(profile_mode, profile)
    _write_legacy_bundle(profiles)


def save_access_point(mode: str, access_point: str) -> None:
    """Persist a successfully discovered Access Point inside the encrypted account profile."""
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    profiles = _read_profiles()
    profile = profiles.get(mode)
    if not isinstance(profile, dict):
        raise ValueError(f"Exness {mode} profile is not configured")
    profile["access_point"] = access_point
    profiles[mode] = profile
    _write_profile(mode, profile)
    _write_legacy_bundle(profiles)


def get_profile(mode: str) -> dict:
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    profile = _read_profile(mode)
    if profile is None:
        raise ValueError(f"Exness {mode} profile is not configured")
    if not str(profile.get("gateway", "")).strip():
        env_name = f"EXN_{mode.upper()}_DISCOVERY_BASE_URL"
        server_gateway = os.getenv(env_name, "").strip()
        if server_gateway:
            host = (urlsplit(server_gateway).hostname or "").lower()
            official_host = (
                urlsplit(server_gateway).scheme == "https"
                and urlsplit(server_gateway).path in ("", "/")
                and not urlsplit(server_gateway).query
                and not urlsplit(server_gateway).fragment
                and (host == "exness.com" or host.endswith(".exness.com")
                     or host == "exness-api.com" or host.endswith(".exness-api.com"))
            )
            if not official_host:
                raise ValueError(f"{env_name} is not a valid HTTPS Exness Gateway URL")
            profile["gateway"] = server_gateway.rstrip("/")
            profiles = _read_profiles()
            profiles[mode] = profile
            _write_profile(mode, profile)
            _write_legacy_bundle(profiles)
    return profile


def profile_status() -> dict:
    result = {}
    for mode in ("demo", "real"):
        try:
            profile = _read_profile(mode)
        except ValueError:
            result[mode] = {"configured": False, "error": "decrypt_failed"}
            continue
        configured = isinstance(profile, dict)
        gateway = (
            str(profile.get("gateway", "")).strip() or os.getenv(f"EXN_{mode.upper()}_DISCOVERY_BASE_URL", "").strip()
        ) if configured else ""
        parsed_gateway = urlsplit(gateway) if gateway else None
        host = (parsed_gateway.hostname or "").lower() if parsed_gateway else ""
        official_host = bool(parsed_gateway and parsed_gateway.scheme == "https"
            and parsed_gateway.path in ("", "/") and not parsed_gateway.query and not parsed_gateway.fragment
            and (host == "exness.com" or host.endswith(".exness.com")
                 or host == "exness-api.com" or host.endswith(".exness-api.com")))
        result[mode] = {
            "configured": configured,
            "account_id_suffix": str(profile.get("account_id", ""))[-4:] if configured else None,
            "gateway_valid": bool(configured and official_host),
            "gateway_requires_update": bool(configured and not official_host),
        }
    return result

"""Encrypted Demo/Real Exness credential profiles. Secrets never leave the backend."""
from __future__ import annotations
import base64, hashlib, json, os, tempfile
from pathlib import Path
from urllib.parse import urlsplit
from cryptography.fernet import Fernet, InvalidToken

VALID_MODES = {"demo", "real"}
ENV_NAME = "EXN_PROFILES_ENCRYPTED"

def _fernet_for(token_name: str) -> Fernet:
    token = os.getenv(token_name, "").strip()
    if len(token) < 32:
        raise ValueError(f"{token_name} is not configured")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(token.encode()).digest()))


def _fernet() -> Fernet:
    """Encrypt with the dedicated key when configured; otherwise retain legacy behavior."""
    if len(os.getenv("TSL_EXNESS_CREDENTIALS_KEY", "").strip()) >= 32:
        return _fernet_for("TSL_EXNESS_CREDENTIALS_KEY")
    return _fernet_for("APP_CONFIG_TOKEN")


def _decrypt_profiles(encrypted: str) -> dict:
    """Read dedicated-key ciphertext first, then legacy APP_CONFIG_TOKEN ciphertext."""
    last_error = None
    for key_name in ("TSL_EXNESS_CREDENTIALS_KEY", "APP_CONFIG_TOKEN"):
        if len(os.getenv(key_name, "").strip()) < 32:
            continue
        try:
            value = json.loads(_fernet_for(key_name).decrypt(encrypted.encode("ascii")))
            if not isinstance(value, dict):
                raise ValueError("Saved Exness profiles have an invalid format")
            return value
        except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
    if last_error is not None:
        raise ValueError("Saved Exness account profiles cannot be decrypted") from None
    raise ValueError("No Exness credentials encryption key is configured")

def _env_path() -> Path:
    configured = os.getenv("TSL_EXNESS_PROFILES_ENV_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = os.getenv("TSL_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "exness_profiles.env"
    return Path(__file__).with_name(".env")

def _read_profiles() -> dict:
    # Read the atomic env file first so multiple backend workers observe profile rotations.
    # When using the durable data directory, read legacy backend/.env once for migration.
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
    return _decrypt_profiles(encrypted)

def save_profile(mode: str, api_key: str, private_key: str, account_id: str, gateway: str) -> None:
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    _fernet()  # Fail clearly before attempting to decrypt any existing profile.
    profiles = _read_profiles()
    profiles[mode] = {"api_key": api_key, "private_key": private_key,
                      "account_id": account_id, "gateway": gateway}
    encrypted = _fernet().encrypt(json.dumps(profiles, separators=(",", ":")).encode()).decode("ascii")
    env_path = _env_path()
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    output, replaced = [], False
    for line in lines:
        name = line.split("=", 1)[0] if "=" in line else ""
        if name == ENV_NAME:
            if not replaced:
                output.append(f"{ENV_NAME}={encrypted}"); replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(f"{ENV_NAME}={encrypted}")
    fd, temp = tempfile.mkstemp(prefix=".env.profiles.", dir=str(env_path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(output).rstrip() + "\n"); stream.flush(); os.fsync(stream.fileno())
        os.chmod(temp, 0o600); os.replace(temp, env_path); os.chmod(env_path, 0o600)
    finally:
        if os.path.exists(temp): os.unlink(temp)
    os.environ[ENV_NAME] = encrypted

def get_profile(mode: str) -> dict:
    if mode not in VALID_MODES:
        raise ValueError("account_mode must be demo or real")
    profile = _read_profiles().get(mode)
    if not isinstance(profile, dict):
        raise ValueError(f"Exness {mode} profile is not configured")
    return profile

def profile_status() -> dict:
    try:
        profiles = _read_profiles()
    except ValueError:
        return {mode: {"configured": False, "error": "decrypt_failed"} for mode in sorted(VALID_MODES)}
    result = {}
    for mode in ("demo", "real"):
        profile = profiles.get(mode)
        configured = isinstance(profile, dict)
        gateway = str(profile.get("gateway", "")).strip() if configured else ""
        host = (urlsplit(gateway).hostname or "").lower() if gateway else ""
        official_host = (
            host == "exness.com" or host.endswith(".exness.com")
            or host == "exness-api.com" or host.endswith(".exness-api.com")
        )
        result[mode] = {
            "configured": configured,
            "account_id_suffix": str(profile.get("account_id", ""))[-4:] if configured else None,
            "gateway_valid": bool(configured and official_host),
            "gateway_requires_update": bool(configured and not official_host),
        }
    return result

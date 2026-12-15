"""Read-only Exness Trader API client (Ed25519 signed GET requests only)."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import time
import threading
from typing import Any
from timeframe_catalog import EXNESS_CANDLE_TIMEFRAMES
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlencode

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class ExnessConfigError(ValueError):
    pass


class ExnessAPIError(RuntimeError):
    pass


# Shared process-local broker state across short-lived clients.
_ACCESS_POINT_CACHE: dict[tuple[str, str, str], tuple[float, str]] = {}
_RATE_LIMIT_UNTIL: dict[tuple[str, str, str], float] = {}
_EXNESS_STATE_LOCK = threading.RLock()
_ACCESS_POINT_TTL_SECONDS = 6 * 60 * 60
_CANDLE_LIMIT_CACHE: dict[tuple[str, str, str], tuple[float, int]] = {}
_CANDLE_LIMIT_TTL_SECONDS = 5 * 60


def _client_state_key(api_key: str, account_id: str, gateway: str) -> tuple[str, str, str]:
    return (gateway, account_id, hashlib.sha256(api_key.encode("utf-8")).hexdigest())


def _cached_access_point(key: tuple[str, str, str]) -> str | None:
    with _EXNESS_STATE_LOCK:
        entry = _ACCESS_POINT_CACHE.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            _ACCESS_POINT_CACHE.pop(key, None)
            return None
        return value


def _retry_delay_seconds(headers: Any, *, maximum: float = 5.0) -> float:
    """Parse Retry-After as delta-seconds or HTTP-date, with a bounded wait."""
    raw = str(headers.get("Retry-After", "") or "").strip()
    if not raw:
        return 0.25
    try:
        seconds = float(raw)
    except (TypeError, ValueError, OverflowError):
        try:
            retry_at = parsedate_to_datetime(raw)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return 0.25
    if not math.isfinite(seconds):
        return 0.25
    return max(0.25, min(maximum, seconds))


def _check_rate_limit(key: tuple[str, str, str]) -> None:
    with _EXNESS_STATE_LOCK:
        remaining = int(max(0, _RATE_LIMIT_UNTIL.get(key, 0.0) - time.monotonic()) + 0.999)
    if remaining:
        raise ExnessAPIError(f"Exness HTTP 429 cooldown active retry_after_seconds={remaining}")


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _base_url(value: str, label: str) -> str:
    parsed = urlsplit(value.strip())
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ExnessConfigError(f"{label} must be an HTTPS base URL without credentials, path, query or fragment")
    return f"https://{parsed.netloc}"


def _discovery_gateway_url(value: str) -> str:
    """Validate the account's Gateway copied from Exness Key Management DNS widget."""
    gateway = _base_url(value, "EXN_DISCOVERY_BASE_URL")
    host = (urlsplit(gateway).hostname or "").lower()
    if not (host == "exness.com" or host.endswith(".exness.com")
            or host == "exness-api.com" or host.endswith(".exness-api.com")):
        raise ExnessConfigError("EXN_DISCOVERY_BASE_URL must be the official Exness Gateway host")
    return gateway


def _load_private_key(value: str) -> Ed25519PrivateKey:
    value = value.strip()
    if value.startswith("-----BEGIN PRIVATE KEY-----"):
        key = serialization.load_pem_private_key(value.encode(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ExnessConfigError("EXN_PRIVATE_KEY must be an Ed25519 PKCS#8 key")
        return key
    if not re.fullmatch(r"[0-9a-fA-F]{128}", value):
        raise ExnessConfigError("EXN_PRIVATE_KEY must be 128 hex characters or unencrypted Ed25519 PKCS#8 PEM")
    raw = bytes.fromhex(value)
    key = Ed25519PrivateKey.from_private_bytes(raw[:32])
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    if public != raw[32:]:
        raise ExnessConfigError("EXN_PRIVATE_KEY public half does not match its seed")
    return key


def signed_get_headers(api_key: str, private_key: Ed25519PrivateKey, path_with_query: str,
                       timestamp_ms: int | None = None) -> dict[str, str]:
    timestamp = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
    payload = json.dumps({
        "api_key": api_key,
        "idempotency_key": "",
        "timestamp": timestamp,
        "sign_version": 1,
        "method": "GET",
        "path": path_with_query,
        "body_hash": _b64url(hashlib.sha256(b"").digest()),
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {
        "EXN-API-KEY": api_key,
        "EXN-IDEMPOTENCY-KEY": "",
        "EXN-TIMESTAMP": str(timestamp),
        "EXN-SIGN-VERSION": "1",
        "EXN-DATA": _b64url(payload),
        "EXN-SIGN": _b64url(private_key.sign(payload)),
    }


class ExnessReadOnlyClient:
    """Only exposes GET operations. No order, modify, or cancel methods exist."""

    def __init__(self, api_key: str, private_key_text: str, account_id: str,
                 discovery_base_url: str, timeout: float = 15.0,
                 account_mode: str | None = None, stored_access_point: str | None = None):
        if not api_key.strip():
            raise ExnessConfigError("EXN_API_KEY is required")
        if not re.fullmatch(r"[1-9][0-9]*", account_id) or int(account_id) > 2**64 - 1:
            raise ExnessConfigError("EXN_ACCOUNT_ID must be a positive uint64 decimal string")
        self.api_key = api_key.strip()
        self.account_id = account_id
        self.private_key = _load_private_key(private_key_text)
        self.gateway = _discovery_gateway_url(discovery_base_url)
        self.timeout = timeout
        self.account_mode = account_mode if account_mode in {"demo", "real"} else None
        self._state_key = _client_state_key(self.api_key, self.account_id, self.gateway)
        self.access_point: str | None = _cached_access_point(self._state_key)
        if isinstance(stored_access_point, str) and stored_access_point.strip():
            try:
                candidate = _base_url(stored_access_point, "Exness saved access_point")
                host = (urlsplit(candidate).hostname or "").lower()
                if (host == "exness.com" or host.endswith(".exness.com")
                        or host == "exness-api.com" or host.endswith(".exness-api.com")):
                    self.access_point = candidate
            except ExnessConfigError:
                self.access_point = None

    @classmethod
    def from_profile(cls, account_mode: str) -> "ExnessReadOnlyClient":
        """Load one encrypted account-scoped profile (demo or real)."""
        from exness_profiles import get_profile
        try:
            profile = get_profile(account_mode)
            gateway = str(profile.get("gateway", "")).strip()
            if not gateway:
                raise ExnessConfigError(
                    "عنوان بوابة Exness غير محفوظ لهذا الحساب. أضِفه من إعدادات الخادم أولاً."
                )
            return cls(profile["api_key"], profile["private_key"], profile["account_id"],
                       gateway, account_mode=account_mode,
                       stored_access_point=profile.get("access_point"))
        except (KeyError, ValueError) as exc:
            raise ExnessConfigError(str(exc)) from None

    @classmethod
    def from_env(cls) -> "ExnessReadOnlyClient":
        encrypted = os.getenv("EXN_CREDENTIALS_ENCRYPTED", "").strip()
        if encrypted:
            try:
                from cryptography.fernet import Fernet, InvalidToken
                payload = None
                for key_name in ("TSL_EXNESS_CREDENTIALS_KEY", "APP_CONFIG_TOKEN"):
                    master = os.getenv(key_name, "").strip()
                    if len(master) < 32:
                        continue
                    material = hashlib.sha256(master.encode("utf-8")).digest()
                    fernet_key = base64.urlsafe_b64encode(material)
                    try:
                        payload = json.loads(Fernet(fernet_key).decrypt(encrypted.encode("ascii")))
                        break
                    except (InvalidToken, ValueError, json.JSONDecodeError):
                        continue
                if not isinstance(payload, dict):
                    raise ExnessConfigError("Saved Exness credentials could not be decrypted; verify the configured credentials key")
                return cls(payload["api_key"], payload["private_key"], payload["account_id"], payload["gateway"])
            except ExnessConfigError:
                raise
            except (KeyError, TypeError):
                raise ExnessConfigError("Saved Exness credentials have an invalid format") from None
        # Legacy environment-based setup remains supported for existing deployments.
        names = ("EXN_API_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL")
        missing = [name for name in names if not os.getenv(name, "").strip()]
        private_text = os.getenv("EXN_PRIVATE_KEY", "").strip()
        private_b64 = os.getenv("EXN_PRIVATE_KEY_B64", "").strip()
        if not private_text and not private_b64: missing.append("EXN_PRIVATE_KEY")
        if missing: raise ExnessConfigError("Missing backend environment settings: " + ", ".join(missing))
        if not private_text:
            try: private_text = base64.b64decode(private_b64, validate=True).decode("utf-8")
            except Exception: raise ExnessConfigError("Stored Exness private key encoding is invalid") from None
        return cls(os.environ["EXN_API_KEY"], private_text, os.environ["EXN_ACCOUNT_ID"],
                   os.environ["EXN_DISCOVERY_BASE_URL"])

    def _get_json(self, host: str, path: str) -> dict[str, Any]:
        # A broker 429 applies account-wide; never retry it automatically.
        _check_rate_limit(self._state_key)
        response = None
        response_host = host
        access_point_refresh = "not_needed"
        for attempt in range(2):
            # Every signed request, including a retry, gets a fresh timestamp/signature.
            response_host = host
            headers = signed_get_headers(self.api_key, self.private_key, path)
            headers["User-Agent"] = "TradeSignalLab/1.34.30"
            headers["Accept"] = "application/json"
            try:
                with httpx.Client(timeout=self.timeout, follow_redirects=False) as client:
                    response = client.get(host + path, headers=headers)
            except httpx.HTTPError as exc:
                if attempt == 0:
                    time.sleep(0.5)
                    continue
                raise ExnessAPIError(f"Exness network request failed: {type(exc).__name__}") from None

            if response.status_code in {500, 502, 503, 504} and attempt == 0:
                retry_host = host
                if host != self.gateway:
                    # An account Access Point may have moved or become unhealthy.
                    # Refresh from the configured official Gateway exactly once.
                    try:
                        retry_host = self.discover_access_point(force=True)
                        access_point_refresh = "succeeded"
                    except ExnessAPIError:
                        # Do not send a second request to an Access Point already
                        # returning 5xx when its official refresh could not be resolved.
                        access_point_refresh = "failed"
                        break
                else:
                    access_point_refresh = "gateway_retry"

                delay = _retry_delay_seconds(response.headers)
                time.sleep(delay)
                host = retry_host
                continue
            break

        if response is None:
            raise ExnessAPIError("Exness request failed without a response")
        if response.is_redirect:
            raise ExnessAPIError("Exness returned a redirect; signed credentials were not forwarded")
        if response.status_code != 200:
            if response.status_code == 429:
                retry_seconds = int(math.ceil(_retry_delay_seconds(response.headers, maximum=900.0)))
                with _EXNESS_STATE_LOCK:
                    _RATE_LIMIT_UNTIL[self._state_key] = time.monotonic() + retry_seconds
                raise ExnessAPIError(
                    f"Exness request failed with HTTP 429 retry_after_seconds={retry_seconds}"
                ) from None

            # Extract only documented, bounded diagnostics; never reflect arbitrary body text.
            metadata = []
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if re.fullmatch(r"[a-z0-9.+-]{1,40}/[a-z0-9.+-]{1,40}", content_type):
                metadata.append(f"content_type={content_type}")
            if content_type == "application/json" or content_type.endswith("+json"):
                try:
                    error_payload = response.json()
                except (TypeError, ValueError):
                    error_payload = None
                if isinstance(error_payload, dict):
                    code = error_payload.get("code")
                    error_message = error_payload.get("error_message")
                    if isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 9999:
                        metadata.append(f"broker_code={code}")
                    if isinstance(error_message, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", error_message):
                        metadata.append(f"broker_error={error_message}")
            request_id = (
                response.headers.get("x-request-id")
                or response.headers.get("x-correlation-id")
                or response.headers.get("cf-ray")
            )
            if isinstance(request_id, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
                metadata.append(f"request_id={request_id}")
            if access_point_refresh == "failed":
                metadata.append("access_point_refresh=failed")
            elif access_point_refresh == "succeeded":
                metadata.append("access_point_refresh=succeeded")
            safe_path = re.sub(r"(/accounts/)[0-9]+(/)", r"\1<account>\2", path)
            upstream_host = urlsplit(response_host).hostname or "unknown-host"
            suffix = " " + " ".join(metadata) if metadata else ""
            raise ExnessAPIError(
                f"Exness upstream HTTP {response.status_code} at {upstream_host}{safe_path}{suffix}"
            )
        try:
            data = response.json()
        except ValueError:
            raise ExnessAPIError("Exness returned a non-JSON response") from None
        if not isinstance(data, dict):
            raise ExnessAPIError("Exness returned an unexpected response shape")
        return data

    def discover_access_point(self, force: bool = False) -> str:
        if force:
            with _EXNESS_STATE_LOCK:
                _ACCESS_POINT_CACHE.pop(self._state_key, None)
                self.access_point = None
        if self.access_point and not force:
            return self.access_point
        cached = _cached_access_point(self._state_key) if not force else None
        if cached:
            self.access_point = cached
            return cached
        # Serialize concurrent discovery calls to prevent duplicate gateway traffic.
        with _EXNESS_STATE_LOCK:
            cached = _cached_access_point(self._state_key) if not force else None
            if cached:
                self.access_point = cached
                return cached
            _check_rate_limit(self._state_key)
            path = f"/v1/trading/access-point?account_id={self.account_id}"
            result = self._get_json(self.gateway, path)
            echoed_account_id = result.get("account_id")
            if not isinstance(echoed_account_id, str) or echoed_account_id != self.account_id:
                raise ExnessAPIError("Exness Access Point discovery account_id did not match the requested account")
            value = result.get("access_point")
            if not isinstance(value, str):
                raise ExnessAPIError("Access Point discovery response did not include access_point")
            access_point = _base_url(value, "Exness access_point")
            host = urlsplit(access_point).hostname or ""
            if not (host == "exness.com" or host.endswith(".exness.com")
                    or host == "exness-api.com" or host.endswith(".exness-api.com")):
                raise ExnessAPIError("Exness returned an Access Point outside approved Exness domains")
            self.access_point = access_point
            _ACCESS_POINT_CACHE[self._state_key] = (
                time.monotonic() + _ACCESS_POINT_TTL_SECONDS, access_point
            )
            if self.account_mode:
                try:
                    from exness_profiles import save_access_point
                    save_access_point(self.account_mode, access_point)
                except (OSError, ValueError):
                    raise ExnessAPIError("Exness Access Point could not be saved for this account") from None
            return access_point

    def read_account(self) -> dict[str, Any]:
        access_point = self.access_point or self.discover_access_point()
        return self._get_json(access_point, f"/v1/configuration/accounts/{self.account_id}/account")

    def read_instrument_conditions(self, instrument: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
            raise ExnessConfigError("Invalid Exness instrument symbol")
        from urllib.parse import quote
        access_point = self.access_point or self.discover_access_point()
        path = f"/v1/configuration/accounts/{self.account_id}/instruments/{quote(instrument, safe='')}/conditions"
        return self._get_json(access_point, path)

    def read_snapshot(self) -> dict[str, Any]:
        access_point = self.access_point or self.discover_access_point()
        return self._get_json(access_point, f"/v1/trading/accounts/{self.account_id}/snapshot")

    def read_limits(self) -> dict[str, Any]:
        access_point = self.access_point or self.discover_access_point()
        return self._get_json(access_point, f"/v1/configuration/accounts/{self.account_id}/limits")

    def read_operation_status(self, operation_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9]{1,20}", str(operation_id)):
            raise ExnessConfigError("operation_id must be a numeric identifier")
        access_point = self.access_point or self.discover_access_point()
        return self._get_json(access_point, f"/v1/trading/accounts/{self.account_id}/operations/{operation_id}")

    def read_instruments(self) -> dict[str, Any]:
        access_point = self.access_point or self.discover_access_point()
        return self._get_json(access_point, f"/v1/configuration/accounts/{self.account_id}/instruments")

    def _candle_request_limit(self) -> int:
        """Read and briefly cache the account-specific Exness candle request limit."""
        with _EXNESS_STATE_LOCK:
            cached = _CANDLE_LIMIT_CACHE.get(self._state_key)
            if cached and cached[0] > time.monotonic():
                return cached[1]
            if cached:
                _CANDLE_LIMIT_CACHE.pop(self._state_key, None)

        payload = self.read_limits()
        limits_root = payload.get("limits", payload)
        rest = limits_root.get("rest", {}) if isinstance(limits_root, dict) else {}
        methods = rest.get("methods", []) if isinstance(rest, dict) else []
        candle_limit = None
        if isinstance(methods, list):
            for method in methods:
                if not isinstance(method, dict) or method.get("http_method") != "GET":
                    continue
                path = method.get("path")
                shape = method.get("limits")
                if isinstance(path, str) and "/market-data/accounts/" in path and path.endswith("/candles") and isinstance(shape, dict):
                    value = shape.get("max_candles_per_request")
                    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                        candle_limit = value
                        break
        if candle_limit is None:
            raise ExnessAPIError("Exness account limits did not include max_candles_per_request for candle history")
        candle_limit = min(candle_limit, 1000)
        with _EXNESS_STATE_LOCK:
            _CANDLE_LIMIT_CACHE[self._state_key] = (
                time.monotonic() + _CANDLE_LIMIT_TTL_SECONDS, candle_limit
            )
        return candle_limit

    def read_candles(self, instrument: str, timeframe: str, start: str,
                     count: int = 300, price_type: str = "bid") -> dict[str, Any]:
        """Fetch bounded historical OHLC candles; GET-only and account scoped."""
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
            raise ExnessConfigError("Invalid Exness instrument symbol")
        allowed_timeframes = set(EXNESS_CANDLE_TIMEFRAMES.values())
        if timeframe not in allowed_timeframes:
            raise ExnessConfigError("Unsupported Exness candle timeframe")
        if price_type not in {"bid", "ask", "both"}:
            raise ExnessConfigError("price_type must be bid, ask or both")
        if not isinstance(count, int) or isinstance(count, bool) or count == 0 or abs(count) > 1000:
            raise ExnessConfigError("count must be a non-zero integer between -1000 and 1000")
        account_limit = self._candle_request_limit()
        if abs(count) > account_limit:
            raise ExnessConfigError(
                f"Requested candle count exceeds this Exness account limit ({account_limit})"
            )
        try:
            normalized_start = self._history_datetime(start, "start")
        except ExnessConfigError:
            raise
        query = urlencode({"instrument": instrument, "timeframe": timeframe,
                           "price_type": price_type, "from": normalized_start, "count": count})
        path = f"/v1/market-data/accounts/{self.account_id}/candles?{query}"
        access_point = self.access_point or self.discover_access_point()
        result = self._get_json(access_point, path)
        candles = result.get("candles")
        if not isinstance(candles, list):
            raise ExnessAPIError("Exness candle response did not include a candles array")
        return result


    @staticmethod
    def _history_datetime(value: str, label: str) -> str:
        """Validate an ISO-8601 timestamp and normalize it to UTC."""
        if not isinstance(value, str) or not value.strip() or len(value) > 64:
            raise ExnessConfigError(f"{label} must be an ISO-8601 date-time")
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ExnessConfigError(f"{label} must be a valid ISO-8601 date-time") from None
        if parsed.tzinfo is None:
            raise ExnessConfigError(f"{label} must include a timezone")
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    def read_deals(self, from_time: str | None = None, to_time: str | None = None,
                   cursor: str | None = None, limit: int = 100,
                   deal_type: str | None = None, instrument: str | None = None) -> dict[str, Any]:
        """Read historical Exness deal events. This method can only issue a signed GET."""
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
            raise ExnessConfigError("limit must be between 1 and 200")

        if cursor is not None:
            if not isinstance(cursor, str) or not cursor.strip() or len(cursor) > 2048:
                raise ExnessConfigError("Invalid Exness history cursor")
            if any(value is not None for value in (from_time, to_time, deal_type, instrument)):
                raise ExnessConfigError("When cursor is supplied, only cursor and limit may be sent")
            params = {"cursor": cursor, "limit": limit}
        else:
            if from_time is None:
                raise ExnessConfigError("from_time is required when cursor is not supplied")
            start = self._history_datetime(from_time, "from_time")
            params = {"from": start, "limit": limit}
            if to_time is not None:
                end = self._history_datetime(to_time, "to_time")
                if datetime.fromisoformat(start.replace("Z", "+00:00")) >= datetime.fromisoformat(end.replace("Z", "+00:00")):
                    raise ExnessConfigError("from_time must be earlier than to_time")
                params["to"] = end
            if deal_type is not None:
                if not isinstance(deal_type, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", deal_type):
                    raise ExnessConfigError("Invalid deal_type filter")
                params["deal_type"] = deal_type
            if instrument is not None:
                if not isinstance(instrument, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
                    raise ExnessConfigError("Invalid Exness instrument filter")
                params["instrument"] = instrument

        query = urlencode(params)
        path = f"/v1/history/accounts/{self.account_id}/deals?{query}"
        access_point = self.access_point or self.discover_access_point()
        result = self._get_json(access_point, path)
        if not isinstance(result.get("items"), list):
            raise ExnessAPIError("Exness deals response did not include an items array")
        return result

    def read_orders(self, from_time: str | None = None, to_time: str | None = None,
                    cursor: str | None = None, limit: int = 100,
                    order_state: str | None = None, instrument: str | None = None) -> dict[str, Any]:
        """Read historical closed Exness orders. This method can only issue a signed GET."""
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
            raise ExnessConfigError("limit must be between 1 and 200")

        if cursor is not None:
            if not isinstance(cursor, str) or not cursor.strip() or len(cursor) > 2048:
                raise ExnessConfigError("Invalid Exness order-history cursor")
            if any(value is not None for value in (from_time, to_time, order_state, instrument)):
                raise ExnessConfigError("When cursor is supplied, only cursor and limit may be sent")
            params = {"cursor": cursor, "limit": limit}
        else:
            if from_time is None:
                raise ExnessConfigError("from_time is required when cursor is not supplied")
            start = self._history_datetime(from_time, "from_time")
            params = {"from": start, "limit": limit}
            if to_time is not None:
                end = self._history_datetime(to_time, "to_time")
                if datetime.fromisoformat(start.replace("Z", "+00:00")) >= datetime.fromisoformat(end.replace("Z", "+00:00")):
                    raise ExnessConfigError("from_time must be earlier than to_time")
                params["to"] = end
            if order_state is not None:
                if not isinstance(order_state, str) or order_state not in {"filled", "cancelled", "rejected"}:
                    raise ExnessConfigError("Invalid Exness historical order_state")
                params["order_state"] = order_state
            if instrument is not None:
                if not isinstance(instrument, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
                    raise ExnessConfigError("Invalid Exness instrument filter")
                params["instrument"] = instrument

        query = urlencode(params)
        path = f"/v1/history/accounts/{self.account_id}/orders?{query}"
        access_point = self.access_point or self.discover_access_point()
        result = self._get_json(access_point, path)
        if not isinstance(result, dict) or not isinstance(result.get("items"), list):
            raise ExnessAPIError("Exness orders response did not include an items array")
        return result

    def read_tick(self, instrument: str, timeout: float = 8.0,
                  max_age_seconds: float = 5.0) -> dict[str, Any]:
        """Read one fresh broker bid/ask tick through the dedicated ticks stream."""
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
            raise ExnessConfigError("Invalid Exness instrument symbol")
        if not 1.0 <= float(timeout) <= 20.0 or not 0.5 <= float(max_age_seconds) <= 30.0:
            raise ExnessConfigError("Invalid live tick timeout or freshness limit")
        import websockets.sync.client
        access_point = self.access_point or self.discover_access_point()
        path = f"/v1/server-events/accounts/{self.account_id}/ws/ticks"
        ws_url = "wss://" + access_point.removeprefix("https://") + path
        try:
            with websockets.sync.client.connect(
                ws_url, additional_headers=self.signed_websocket_headers(path), subprotocols=["exness-ws-protocol"],
                open_timeout=min(float(timeout), 12.0), close_timeout=3,
                proxy=None, max_size=1_048_576
            ) as websocket:
                websocket.send(json.dumps({"id": "tsl-entry-quote",
                    "subscribe": {"event": "ticks", "instruments": [instrument.upper()]}},
                    separators=(",", ":")))
                deadline = time.monotonic() + float(timeout)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("live_tick_timeout")
                    raw = websocket.recv(timeout=remaining)
                    try:
                        event = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("instrument", "").upper() != instrument.upper():
                        if "error_message" in event:
                            raise ExnessAPIError("Exness tick stream error: " + str(event["error_message"])[:120])
                        continue
                    try:
                        bid, ask = float(event["bid"]), float(event["ask"])
                        stamp = datetime.fromisoformat(str(event["timestamp"]).replace("Z", "+00:00"))
                        if stamp.tzinfo is None:
                            raise ValueError
                        age = time.time() - stamp.timestamp()
                    except (KeyError, TypeError, ValueError, OverflowError):
                        raise ExnessAPIError("Exness returned an invalid live tick") from None
                    if not all(map(math.isfinite, (bid, ask, age))) or bid <= 0 or ask < bid:
                        raise ExnessAPIError("Exness returned invalid bid/ask values")
                    if age < -2 or age > float(max_age_seconds):
                        raise ExnessAPIError("Exness live tick is stale")
                    return {"instrument": instrument.upper(), "bid": bid, "ask": ask,
                            "timestamp": stamp.astimezone(timezone.utc).isoformat(),
                            "age_seconds": round(max(0.0, age), 3)}
        except ExnessAPIError:
            raise
        except Exception as exc:
            raise ExnessAPIError("Could not obtain a fresh Exness tick: " + type(exc).__name__) from None

    def signed_websocket_headers(self, path: str) -> dict[str, str]:
        """Sign the WebSocket GET handshake using its exact path and query."""
        return signed_get_headers(self.api_key, self.private_key, path)


def configuration_status() -> dict[str, Any]:
    required = ("EXN_API_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL")
    legacy_configured = bool(os.getenv("EXN_CREDENTIALS_ENCRYPTED", "").strip()) or (
        all(os.getenv(name, "").strip() for name in required) and bool(
            os.getenv("EXN_PRIVATE_KEY", "").strip() or os.getenv("EXN_PRIVATE_KEY_B64", "").strip()))
    try:
        from exness_profiles import profile_status
        profiles = profile_status()
        profile_configured = any(item.get("configured") for item in profiles.values())
    except Exception:
        profiles = {"demo": {"configured": False}, "real": {"configured": False}}
        profile_configured = False
    configured = legacy_configured or profile_configured
    return {
        "broker": "Exness", "api": "Trader API", "configured": configured,
        "account_profiles": profiles,
        "missing_settings": ([] if configured else ["at least one encrypted Exness account profile or legacy EXN_* settings"]),
        "scope_expected": "Trading Read-only for data access; one Trading Full key per trading account is required for order execution",
        "execution": "disabled", "connection_verified": False,
        "note": "Configuration presence is not proof of authentication. Test each Demo/Real profile independently before use.",
    }

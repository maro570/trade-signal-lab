"""Explicitly gated Exness order transport for separately selected Demo and Real profiles."""
from __future__ import annotations
import hashlib, json, re, time
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode, urlsplit
import httpx
from exness_api import ExnessReadOnlyClient, ExnessAPIError, _b64url
from app_version import API_VERSION


def signed_mutation_headers(api_key: str, private_key, method: str, path: str,
                            body: bytes, idempotency_key: str,
                            timestamp_ms: int | None = None) -> dict[str, str]:
    if method not in {"POST", "PATCH", "DELETE"}:
        raise ValueError("Unsupported mutating HTTP method")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{5,128}", idempotency_key):
        raise ValueError("Invalid idempotency key")
    timestamp = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
    payload = json.dumps({
        "api_key": api_key, "idempotency_key": idempotency_key,
        "timestamp": timestamp, "sign_version": 1, "method": method,
        "path": path, "body_hash": _b64url(hashlib.sha256(body).digest()),
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {
        "EXN-API-KEY": api_key, "EXN-IDEMPOTENCY-KEY": idempotency_key,
        "EXN-TIMESTAMP": str(timestamp), "EXN-SIGN-VERSION": "1",
        "EXN-DATA": _b64url(payload), "EXN-SIGN": _b64url(private_key.sign(payload)),
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": f"TradeSignalLab/{API_VERSION}",
    }


def _positive_decimal(label: str, value: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"[+]?(?:(?:0*[1-9][0-9]*)(?:\.[0-9]+)?|0+\.[0-9]*[1-9][0-9]*)", value):
        raise ValueError(f"{label} must be a positive decimal string")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label} is invalid") from None
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{label} must be positive and finite")
    return result


def validate_instrument_volume(volume: str, conditions: dict[str, Any], hard_cap: Decimal = Decimal("0.01")) -> None:
    requested = _positive_decimal("volume", volume)
    try:
        minimum = Decimal(str(conditions["volume_min"]))
        maximum = Decimal(str(conditions["volume_max"]))
        step = Decimal(str(conditions["volume_step"]))
    except (KeyError, InvalidOperation, TypeError):
        raise ValueError("Exness instrument volume rules are incomplete") from None
    if not all(v.is_finite() for v in (minimum, maximum, step)) or min(minimum, maximum, step) <= 0:
        raise ValueError("Exness instrument volume rules are invalid")
    if requested < minimum or requested > maximum or requested > hard_cap:
        raise ValueError("Requested volume is outside instrument limits or the 0.01 hard safety cap")
    if (requested - minimum) % step != 0:
        raise ValueError("Requested volume does not align with the instrument volume_step")


def validate_price_precision(label: str, value: str, conditions: dict[str, Any]) -> None:
    price = _positive_decimal(label, value)
    digits = conditions.get("point_digits")
    if not isinstance(digits, int) or digits < 0 or digits > 12:
        raise ValueError("Exness instrument point_digits is unavailable or invalid")
    if max(0, -price.as_tuple().exponent) > digits:
        raise ValueError(f"{label} exceeds the instrument's {digits}-digit price precision")


class ExnessLiveClient(ExnessReadOnlyClient):
    """Small allow-listed set of mutating methods; caller must enforce safety gates."""

    def _mutate_json(self, method: str, path: str, body: bytes, idempotency_key: str) -> dict[str, Any]:
        access_point = self.access_point or self.discover_access_point()
        headers = signed_mutation_headers(self.api_key, self.private_key, method, path, body, idempotency_key)
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=False) as client:
                response = client.request(method, access_point + path, content=body, headers=headers)
        except httpx.HTTPError as exc:
            raise ExnessAPIError(
                f"Exness mutation outcome is unknown after {type(exc).__name__}; "
                "outcome_not_confirmed_reconcile_before_retry"
            ) from None
        if response.is_redirect:
            raise ExnessAPIError("Exness returned a redirect; mutation was not followed")
        if response.status_code != 202:
            # Never retry a mutation automatically: a transport/server failure can
            # leave the broker outcome uncertain. Surface only bounded, documented
            # diagnostics so the operator can reconcile before any retry.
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
            safe_path = re.sub(r"(/accounts/)[0-9]+(/)", r"\1<account>\2", path)
            upstream_host = urlsplit(access_point).hostname or "unknown-host"
            suffix = " " + " ".join(metadata) if metadata else ""
            raise ExnessAPIError(
                f"Exness mutation upstream HTTP {response.status_code} at {upstream_host}{safe_path}{suffix}; "
                "outcome_not_confirmed_reconcile_before_retry"
            )
        try:
            data = response.json()
        except ValueError:
            raise ExnessAPIError("Exness returned a non-JSON mutation acknowledgement") from None
        if (not isinstance(data, dict)
                or not re.fullmatch(r"[0-9]{1,20}", str(data.get("operation_id", "")))
                or data.get("status") != "accepted"):
            raise ExnessAPIError("Exness returned an invalid mutation acknowledgement")
        if data.get("client_request_id") not in (None, idempotency_key):
            raise ExnessAPIError("Exness acknowledgement idempotency correlation did not match")
        return data

    def open_position(self, instrument: str, side: str, volume: str,
                      idempotency_key: str, stop_loss_price: str,
                      take_profit_price: str, hard_cap: Decimal | None = None) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
            raise ValueError("Invalid instrument")
        if side not in {"buy", "sell"}:
            raise ValueError("side must be buy or sell")
        for label, value in (("volume", volume), ("stop_loss_price", stop_loss_price),
                             ("take_profit_price", take_profit_price)):
            _positive_decimal(label, value)
        conditions = self.read_instrument_conditions(instrument)
        if conditions.get("trade_mode") != "enabled":
            raise ValueError("Exness reports that trading is disabled for this instrument")
        # The caller passes the cap for the account it is submitting to. Without one the
        # function's own conservative default applies, which is the real-account ceiling.
        if hard_cap is None:
            validate_instrument_volume(volume, conditions)
        else:
            validate_instrument_volume(volume, conditions, hard_cap=hard_cap)
        validate_price_precision("stop_loss_price", stop_loss_price, conditions)
        validate_price_precision("take_profit_price", take_profit_price, conditions)
        path = f"/v1/trading/accounts/{self.account_id}/positions"
        body = json.dumps({"instrument": instrument, "side": side, "volume": volume,
                           "stop_loss_price": stop_loss_price,
                           "take_profit_price": take_profit_price},
                          separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return self._mutate_json("POST", path, body, idempotency_key)

    def close_position(self, position_id: str, idempotency_key: str,
                       volume: str | None = None) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9]{1,20}", str(position_id)):
            raise ValueError("Invalid position_id")
        query = ""
        if volume is not None:
            _positive_decimal("volume", volume)
            query = "?" + urlencode({"volume": volume})
        path = f"/v1/trading/accounts/{self.account_id}/positions/{position_id}{query}"
        return self._mutate_json("DELETE", path, b"", idempotency_key)

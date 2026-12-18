import json
from dataclasses import dataclass
from typing import Any

import httpx

CODE_BY_STATUS = {
    400: "invalid_argument",
    401: "unauthenticated",
    403: "permission_denied",
    404: "not_found",
    409: "aborted",
    429: "resource_exhausted",
    499: "canceled",
    500: "internal",
    501: "unimplemented",
    502: "unavailable",
    503: "unavailable",
    504: "deadline_exceeded",
}


@dataclass(frozen=True)
class Violation:
    field: str
    rule: str
    message: str


class BillingError(Exception):
    """Any failed call. `reason` is the google.rpc.ErrorInfo i18n key, e.g. billingInsufficientFunds."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        http_status: int | None = None,
        reason: str | None = None,
        violations: list[Violation] | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.reason = reason
        self.violations = violations or []
        self.request_id = request_id


class AuthenticationError(BillingError):
    pass


class ValidationError(BillingError):
    pass


class InsufficientFundsError(BillingError):
    pass


class IdempotencyConflictError(BillingError):
    pass


class RateLimitedError(BillingError):
    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after = retry_after
        """Seconds to wait, from Retry-After, when the server sent it."""


def _detail(details: Any, type_name: str) -> dict[str, Any]:
    for detail in details if isinstance(details, list) else []:
        if isinstance(detail, dict) and detail.get("type") == type_name:
            debug = detail.get("debug")
            return debug if isinstance(debug, dict) else {}
    return {}


def _violations(debug: dict[str, Any]) -> list[Violation]:
    out = []
    for v in debug.get("violations") or []:
        elements = (v.get("field") or {}).get("elements") or []
        out.append(
            Violation(
                field=".".join(e.get("fieldName", "") for e in elements),
                rule=v.get("ruleId", ""),
                message=v.get("message", ""),
            )
        )
    return out


def error_from_response(res: httpx.Response) -> BillingError:
    """Maps a non-2xx response; non-JSON bodies (proxies, gateways) become Connect errors by HTTP status."""
    parsed: Any = None
    if "json" in res.headers.get("content-type", ""):
        try:
            parsed = json.loads(res.content)
        except ValueError:
            parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("code"), str):
        code = parsed["code"]
        message = str(parsed.get("message", ""))
        details = parsed.get("details")
    else:
        code = CODE_BY_STATUS.get(res.status_code, "unknown")
        message = res.text.strip() or res.reason_phrase or f"HTTP {res.status_code}"
        details = None
    reason = _detail(details, "google.rpc.ErrorInfo").get("reason")
    init: dict[str, Any] = {
        "code": code,
        "http_status": res.status_code,
        "reason": reason if isinstance(reason, str) else None,
        "violations": _violations(_detail(details, "buf.validate.Violations")),
        "request_id": res.headers.get("x-request-id"),
    }
    if code == "unauthenticated":
        return AuthenticationError(message, **init)
    if code == "resource_exhausted":
        try:
            retry_after: float | None = float(res.headers["retry-after"])
        except (KeyError, ValueError):
            retry_after = None
        return RateLimitedError(message, retry_after=retry_after, **init)
    if init["reason"] == "billingInsufficientFunds":
        return InsufficientFundsError(message, **init)
    if init["reason"] == "billingIdempotencyConflict":
        return IdempotencyConflictError(message, **init)
    if code == "invalid_argument":
        return ValidationError(message, **init)
    return BillingError(message, **init)

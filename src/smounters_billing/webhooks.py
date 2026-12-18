import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from hmac import compare_digest
from typing import Any

from .sign import hmac_hex

_SIGNATURE = re.compile(r"^v1=[0-9a-f]{64}$")
_DIGITS = re.compile(r"^\d+$")


class WebhookError(Exception):
    pass


class WebhookSignatureError(WebhookError):
    def __init__(self, message: str = "invalid webhook signature") -> None:
        super().__init__(message)


class WebhookTimestampError(WebhookError):
    def __init__(self, message: str = "webhook timestamp is outside the tolerance") -> None:
        super().__init__(message)


@dataclass(frozen=True)
class WebhookEvent:
    id: str
    type: str
    created_at: str
    data: Any


def _header(headers: Mapping[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    if (value := headers.get(name)) is not None:
        return value
    return next((v for k, v in headers.items() if k.lower() == name), None)


def verify(
    raw_body: str | bytes,
    secret: str,
    headers: Mapping[str, str] | None = None,
    *,
    webhook_id: str | None = None,
    timestamp: str | int | None = None,
    signature: str | None = None,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> WebhookEvent:
    """Checks the signature over the raw body, then the age of the event. Returns the parsed event.

    id, timestamp and signature come from the sm-webhook-* headers unless given directly.
    """
    body = raw_body.encode() if isinstance(raw_body, str) else raw_body
    wid = webhook_id or _header(headers, "sm-webhook-id")
    ts = str(timestamp if timestamp is not None else _header(headers, "sm-webhook-timestamp") or "")
    sig = signature or _header(headers, "sm-webhook-signature") or ""
    if not wid or not _SIGNATURE.match(sig):
        raise WebhookSignatureError
    expected = "v1=" + hmac_hex(secret, f"{wid}.{ts}.".encode() + body)
    if not compare_digest(expected.encode(), sig.encode()):
        raise WebhookSignatureError
    if not _DIGITS.match(ts):
        raise WebhookTimestampError("webhook timestamp is missing or malformed")
    current = time.time() if now is None else now
    if abs(current - int(ts)) > tolerance_seconds:
        raise WebhookTimestampError
    event = json.loads(body)
    return WebhookEvent(
        id=event["id"], type=event["type"], created_at=event["created_at"], data=event["data"]
    )

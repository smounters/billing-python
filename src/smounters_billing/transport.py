import asyncio
import json
import time
from collections.abc import Mapping
from email.utils import parsedate_to_datetime
from importlib.metadata import version
from random import random
from typing import Any, TypeVar
from uuid import uuid4

import httpx
from pydantic import BaseModel

from .errors import BillingError, error_from_response
from .sign import sign_request

Req = TypeVar("Req", bound=BaseModel)
Res = TypeVar("Res", bound=BaseModel)

DEFAULT_BASE_URL = "https://api.smounters.com"
RETRY_STATUS = {429, 502, 503, 504}
USER_AGENT = f"smounters-billing-python/{version('smounters-billing')}"

sleep = time.sleep
asleep = asyncio.sleep


def uuidv7() -> str:
    """UUIDv7 (RFC 9562): 48-bit unix ms, then random bits."""
    raw = bytearray(uuid4().bytes)
    raw[:6] = int(time.time() * 1000).to_bytes(6, "big")
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    h = raw.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def backoff(attempt: int) -> float:
    """Full jitter: a random delay up to 0.5 s * 2^attempt, capped at 8 s."""
    return random() * min(8.0, 0.5 * 2**attempt)


def retry_after(res: httpx.Response) -> float | None:
    value = res.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


class _Base:
    def __init__(
        self, api_key: str, secret: str, base_url: str, timeout: float, max_retries: int
    ) -> None:
        if not api_key or not secret:
            raise ValueError("api_key and secret are required")
        self._api_key = api_key
        self._secret = secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries

    def _prepare(
        self,
        procedure: str,
        request: BaseModel | Mapping[str, Any] | None,
        request_type: type[Req],
    ) -> tuple[bytes, bool]:
        if request is None:
            model = request_type()
        elif isinstance(request, request_type):
            model = request
        else:
            model = request_type.model_validate(request)
        # Only what the caller set: zero defaults of unset fields would collide in oneofs.
        data = model.model_dump(mode="json", by_alias=True, exclude_none=True, exclude_unset=True)
        # The key makes a repeated call safe: set once, before the first attempt, reused by retries.
        if "idempotency_key" in request_type.model_fields and not data.get("idempotencyKey"):
            data["idempotencyKey"] = uuidv7()
        body = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        method = procedure.rsplit("/", 1)[-1]
        return body, method.startswith(("Get", "List")) or bool(data.get("idempotencyKey"))

    def _headers(self, procedure: str, body: bytes) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "connect-protocol-version": "1",
            "user-agent": USER_AGENT,
            "sm-api-key": self._api_key,
            **sign_request(self._secret, procedure, body),
        }

    def _url(self, procedure: str) -> str:
        return f"{self._base_url}/rpc/{procedure}"

    def _expired(self) -> BillingError:
        return BillingError("the call timed out", code="deadline_exceeded")

    @staticmethod
    def _network_error(exc: httpx.TransportError) -> BillingError:
        code = "deadline_exceeded" if isinstance(exc, httpx.TimeoutException) else "unavailable"
        return BillingError(str(exc) or type(exc).__name__, code=code)


class Transport(_Base):
    """Signs each POST over its exact body bytes; retries the safe cases, re-signing each attempt."""

    def __init__(
        self,
        http: httpx.Client,
        api_key: str,
        secret: str,
        base_url: str,
        timeout: float,
        max_retries: int,
    ) -> None:
        super().__init__(api_key, secret, base_url, timeout, max_retries)
        self._http = http

    def call(
        self,
        procedure: str,
        request: BaseModel | Mapping[str, Any] | None,
        request_type: type[Req],
        response_type: type[Res],
    ) -> Res:
        body, retryable = self._prepare(procedure, request, request_type)
        deadline = time.monotonic() + self._timeout
        attempt = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise self._expired()
            try:
                res = self._http.post(
                    self._url(procedure),
                    content=body,
                    headers=self._headers(procedure, body),
                    timeout=remaining,
                )
            except httpx.TransportError as exc:
                if not retryable or attempt >= self._max_retries:
                    raise self._network_error(exc) from exc
                sleep(backoff(attempt))
            else:
                if res.is_success:
                    return response_type.model_validate_json(res.content)
                if (
                    not retryable
                    or attempt >= self._max_retries
                    or res.status_code not in RETRY_STATUS
                ):
                    raise error_from_response(res)
                wait = retry_after(res) if res.status_code == 429 else None
                sleep(backoff(attempt) if wait is None else wait)
            attempt += 1


class AsyncTransport(_Base):
    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        secret: str,
        base_url: str,
        timeout: float,
        max_retries: int,
    ) -> None:
        super().__init__(api_key, secret, base_url, timeout, max_retries)
        self._http = http

    async def call(
        self,
        procedure: str,
        request: BaseModel | Mapping[str, Any] | None,
        request_type: type[Req],
        response_type: type[Res],
    ) -> Res:
        body, retryable = self._prepare(procedure, request, request_type)
        deadline = time.monotonic() + self._timeout
        attempt = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise self._expired()
            try:
                res = await self._http.post(
                    self._url(procedure),
                    content=body,
                    headers=self._headers(procedure, body),
                    timeout=remaining,
                )
            except httpx.TransportError as exc:
                if not retryable or attempt >= self._max_retries:
                    raise self._network_error(exc) from exc
                await asleep(backoff(attempt))
            else:
                if res.is_success:
                    return response_type.model_validate_json(res.content)
                if (
                    not retryable
                    or attempt >= self._max_retries
                    or res.status_code not in RETRY_STATUS
                ):
                    raise error_from_response(res)
                wait = retry_after(res) if res.status_code == 429 else None
                await asleep(backoff(attempt) if wait is None else wait)
            attempt += 1

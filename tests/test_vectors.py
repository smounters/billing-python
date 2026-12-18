import dataclasses
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from smounters_billing import (
    BillingClient,
    WebhookSignatureError,
    WebhookTimestampError,
    webhooks,
)
from smounters_billing.sign import sign_request

VECTORS: dict[str, Any] = json.loads((Path(__file__).parent / "vectors.json").read_text())


@pytest.mark.parametrize("v", VECTORS["request_signing"], ids=lambda v: v["nonce"])
def test_request_signing(v: dict[str, Any]) -> None:
    sig = sign_request(
        v["secret"],
        v["procedure"],
        v["body"].encode(),
        timestamp=v["timestamp"],
        nonce=v["nonce"],
    )
    assert sig == {k: v["headers"][k] for k in ("sm-timestamp", "sm-nonce", "sm-signature")}


@pytest.mark.parametrize("c", VECTORS["webhook_signing"]["cases"], ids=lambda c: c["name"])
def test_webhook_signing(c: dict[str, Any]) -> None:
    def run() -> webhooks.WebhookEvent:
        return webhooks.verify(
            c["body"].encode(),
            c["secret"],
            {
                "sm-webhook-id": c["id"],
                "sm-webhook-timestamp": str(c["timestamp"]),
                "sm-webhook-signature": c["header"],
            },
            tolerance_seconds=VECTORS["webhook_signing"]["tolerance_seconds"],
            now=c["now"],
        )

    if c["expected"] == "valid":
        event = run()
        assert event.id == c["id"]
        assert event.type == "payment.recorded"
    elif c["expected"] == "expired":
        with pytest.raises(WebhookTimestampError):
            run()
    else:
        with pytest.raises(WebhookSignatureError):
            run()


@pytest.mark.parametrize("v", VECTORS["errors"], ids=lambda v: v["name"])
def test_error_vectors(v: dict[str, Any]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            v["http_status"], content=v["body"], headers={"content-type": v["content_type"]}
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = BillingClient(
        "smk_test_vectorkey01", "test_secret_vector_0001", max_retries=0, http_client=http
    )
    with pytest.raises(Exception) as info:
        client.customers.list_customers()
    err = info.value
    expected = v["expected"]
    assert type(err).__name__ in {"BillingError", "AuthenticationError", "ValidationError"}
    assert err.code == expected["code"]  # type: ignore[attr-defined]
    assert err.message == expected["message"]  # type: ignore[attr-defined]
    assert err.http_status == v["http_status"]  # type: ignore[attr-defined]
    assert err.reason == expected["reason"]  # type: ignore[attr-defined]
    assert [dataclasses.asdict(x) for x in err.violations] == expected["violations"]  # type: ignore[attr-defined]

# smounters-billing

Official SMounters Billing SDK for Python 3.11+ (sync and async, typed with pydantic v2).
Documentation: <https://docs.smounters.com>.

> **Server only.** The API secret signs every request. Never put it in a browser, a mobile app or a log.

## Install

```sh
pip install smounters-billing
```

Requires Python 3.11 or newer. Dependencies: `httpx` and `pydantic`.

## Quick start

```python
from decimal import Decimal
import os

from smounters_billing import BillingClient, Money, billing

with BillingClient(os.environ["SMOUNTERS_API_KEY"], os.environ["SMOUNTERS_SECRET"]) as client:
    # Create a customer (external_id is your own user id).
    created = client.customers.create_customer(
        billing.CreateCustomerRequest(
            customer=billing.Customer(external_id="user-42", email="ann@example.com")
        )
    )
    customer_id = created.customer.id

    # Record a payment that tops up the balance; external_id is your payment id, required.
    client.customers.record_customer_payment(
        billing.RecordCustomerPaymentRequest(
            customer_id=customer_id,
            amount=Money(amount=Decimal("10.50"), currency="USD"),
            purpose=billing.BillingPaymentPurpose.BALANCE,
            external_id="pay-1001",
        )
    )

    # Charge a usage cost from the balance; external_ref is your own reference.
    client.customers.charge_usage(
        billing.ChargeUsageRequest(
            customer_id=customer_id,
            cost=billing.UsageCost(amount=Money(amount="0.25", currency="USD")),
            external_ref="job-123",
        )
    )

    # Catalog reads.
    plans = client.catalog.list_plans()
```

Async, the same calls with `await`:

```python
import asyncio
import os

from smounters_billing import AsyncBillingClient, Money, billing


async def main() -> None:
    async with AsyncBillingClient(
        os.environ["SMOUNTERS_API_KEY"], os.environ["SMOUNTERS_SECRET"]
    ) as client:
        created = await client.customers.create_customer(
            billing.CreateCustomerRequest(customer=billing.Customer(external_id="user-42"))
        )
        await client.customers.record_customer_payment(
            billing.RecordCustomerPaymentRequest(
                customer_id=created.customer.id,
                amount=Money(amount="10.50", currency="USD"),
                purpose=billing.BillingPaymentPurpose.BALANCE,
                external_id="pay-1001",
            )
        )
        await client.customers.charge_usage(
            billing.ChargeUsageRequest(
                customer_id=created.customer.id,
                cost=billing.UsageCost(amount=Money(amount="0.25", currency="USD")),
                external_ref="job-123",
            )
        )
        plans = await client.catalog.list_plans()


asyncio.run(main())
```

Every method takes a request model, a plain dict (camelCase or snake_case keys) or nothing:
`client.customers.get_customer({"external_id": "user-42"})`. Responses are pydantic models with snake_case
attributes. Fields are optional because the server omits empty values: check `None` where it matters.

Money is `Money(amount, currency)`. Pass `amount` as `Decimal` or `str`, never `float` (it is rejected).
On the wire it is a plain decimal string without exponent (`"10.5"`), and it is a `Decimal` when you read it.
Unknown fields and unknown enum values in a response are kept, not errors.

### Keys, URLs and test mode

- `api_key` is `smk_...`; a key with the `smk_test_` prefix works in test mode (test customers, test limits).
- `base_url` defaults to `https://api.smounters.com`. Use `https://dev-api.smounters.com` for the dev stand.
- `timeout` (default 30 s) covers a call with its retries. `max_retries` (default 3) applies to safe retries only.
- `http_client` takes your own `httpx.Client` / `httpx.AsyncClient` (proxies, mTLS, a mock transport in tests);
  the SDK does not close a client it did not create.

### Idempotency and retries

Every request that has an `idempotency_key` field gets a UUIDv7 key from the SDK (sent as `idempotencyKey` in the
body), and retries reuse it. Pass your own key to make a repeat across processes safe too.
Reads (`get_*`, `list_*`) and calls with a key are retried on 429, 502, 503, 504 and network errors, honouring
`Retry-After`, with exponential backoff and jitter. Writes without a key are never retried.
Every attempt is signed again with a new timestamp and nonce.

## Errors

All failures are `BillingError` (`code`, `message`, `reason`, `violations`, `http_status`, `request_id`).
Frequent cases have their own classes:

```python
from smounters_billing import (
    AuthenticationError,
    BillingError,
    IdempotencyConflictError,
    InsufficientFundsError,
    RateLimitedError,
    ValidationError,
)

try:
    client.customers.charge_usage(request)
except InsufficientFundsError:
    ...  # not enough balance
except RateLimitedError as err:
    print("retry after", err.retry_after, "s")
except ValidationError as err:
    print(err.violations)  # [Violation(field, rule, message)]
except BillingError as err:
    print(err.code, err.reason, err.request_id)
```

`reason` is an i18n key (for example `billingInsufficientFunds`). `AuthenticationError` means a bad key or signature.

## Pagination

```python
from smounters_billing import billing, paginate

for customer in paginate(client.customers.list_customers, billing.ListCustomersRequest()):
    print(customer.external_id)
```

`paginate_async` does the same with `async for`. Offset lists stop at `result.page.total`; keyset lists
(audit, ledger, deliveries) follow `result.page.next_token`.

## Webhooks

Each endpoint has its own secret, shown once when the endpoint is created. Verify the raw body before parsing it:
the signature covers the exact bytes received, so read `await request.body()` and do not re-serialize JSON.

FastAPI:

```python
import os

from fastapi import FastAPI, HTTPException, Request

from smounters_billing import WebhookError, webhooks

app = FastAPI()


@app.post("/webhooks/smounters")
async def smounters_webhook(request: Request) -> dict[str, bool]:
    raw_body = await request.body()
    try:
        event = webhooks.verify(raw_body, os.environ["SMOUNTERS_WEBHOOK_SECRET"], request.headers)
    except WebhookError:
        raise HTTPException(status_code=400, detail="invalid") from None
    if event.type == "payment.recorded":
        ...  # handle event.data; deduplicate by event.id
    return {"ok": True}
```

`verify` returns a `WebhookEvent` (`id`, `type`, `created_at`, `data`) and raises `WebhookSignatureError` or
`WebhookTimestampError` (both subclasses of `WebhookError`). The signature covers `id.timestamp.body`, is compared in
constant time, and events older than 300 s are rejected (`tolerance_seconds`).

## Tests

```sh
uv run pytest   # signing, webhook and error vectors, retries, pagination: no network
```

The live scenario (`tests/test_live.py`, marker `live`) runs against the dev server on a schedule and on demand
(Actions, live), once with the sync and once with the async client. It needs the repo secrets `BILLING_API_KEY`,
`BILLING_API_SECRET` and `BILLING_BASE_URL`; without `BILLING_API_KEY` it is skipped.
Locally:

```sh
BILLING_API_KEY=... BILLING_API_SECRET=... BILLING_BASE_URL=https://dev-api.smounters.com uv run pytest -m live
```

## Development

```sh
uv sync
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
scripts/gen.sh [path-to-smounters-apps]   # default ../smounters-apps
```

`src/smounters_billing/models` and `api.py` are generated from the SMounters OpenAPI document
(`apps/docs-billing/gen/openapi.json`); do not edit them by hand. `gen.sh` also copies the reference
`tests/vectors.json`. The models come from [datamodel-code-generator](https://github.com/koxudaxi/datamodel-code-generator)
0.114.0: it is actively maintained (a release every few weeks), reads OpenAPI 3.1 and writes pydantic v2 models
with snake_case attributes over the camelCase wire names, open enums and per-package modules. Before generating,
`scripts/prepare_schema.py` drops validation constraints and `required` (the server validates; the SDK must read any
response) and shortens enum member names.

## License

MIT

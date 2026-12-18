import json
import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from smounters_billing import (
    AsyncBillingClient,
    AuthenticationError,
    BillingClient,
    BillingError,
    IdempotencyConflictError,
    InsufficientFundsError,
    Money,
    RateLimitedError,
    ValidationError,
    billing,
    common,
    paginate,
    paginate_async,
    transport,
)
from smounters_billing.models.rpc.v1.billing import BillingPaymentPurpose

KEY, SECRET = "smk_test_vectorkey01", "test_secret_vector_0001"
UUID = "0190f3a2-7b1c-7d2e-8f3a-000000000001"
UUID7 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def ok(body: str = "{}") -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "application/json"})


def failure(status: int, body: str, **headers: str) -> httpx.Response:
    return httpx.Response(
        status, content=body, headers={"content-type": "application/json", **headers}
    )


class Stub:
    """Plays queued responses (or raises queued exceptions) and records the requests."""

    def __init__(self, *queue: httpx.Response | Exception) -> None:
        self.queue = list(queue)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def client(self, retries: int = 3) -> BillingClient:
        http = httpx.Client(transport=httpx.MockTransport(self))
        return BillingClient(KEY, SECRET, max_retries=retries, http_client=http)

    def aclient(self, retries: int = 3) -> AsyncBillingClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return AsyncBillingClient(KEY, SECRET, max_retries=retries, http_client=http)


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def asleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(transport, "sleep", slept.append)
    monkeypatch.setattr(transport, "asleep", asleep)
    monkeypatch.setattr(transport, "random", lambda: 0.5)
    return slept


PAYMENT = billing.RecordCustomerPaymentRequest(
    customer_id=UUID,
    amount=Money(amount="10.50", currency="USD"),
    purpose=BillingPaymentPurpose.BALANCE,
)


def test_request_shape_and_signature() -> None:
    stub = Stub(ok())
    stub.client().customers.list_customers()
    req = stub.requests[0]
    assert req.method == "POST"
    assert (
        str(req.url) == "https://api.smounters.com/rpc/rpc.v1.billing.CustomerService/ListCustomers"
    )
    assert req.content == b"{}"
    assert req.headers["sm-api-key"] == KEY
    assert req.headers["content-type"] == "application/json"
    assert req.headers["user-agent"].startswith("smounters-billing-python/")
    from smounters_billing.sign import sign_request

    sig = sign_request(
        SECRET,
        "rpc.v1.billing.CustomerService/ListCustomers",
        b"{}",
        timestamp=req.headers["sm-timestamp"],
        nonce=req.headers["sm-nonce"],
    )
    assert req.headers["sm-signature"] == sig["sm-signature"]


def test_money_is_decimal_string_without_exponent() -> None:
    stub = Stub(ok())
    stub.client().customers.record_customer_payment(
        PAYMENT.model_copy(update={"amount": Money(amount="1E+1", currency="USD")})
    )
    body = json.loads(stub.requests[0].content)
    assert body["amount"] == {"amount": "10", "currency": "USD"}
    with pytest.raises(ValueError, match="not float"):
        Money(amount=1.5)


def test_dict_request_and_idempotency_key() -> None:
    stub = Stub(ok())
    stub.client().customers.record_customer_payment(
        {"customerId": UUID, "amount": {"amount": "1", "currency": "USD"}}
    )
    body = json.loads(stub.requests[0].content)
    assert UUID7.match(body["idempotencyKey"])


def test_unknown_fields_and_enum_values_are_kept() -> None:
    body = json.dumps(
        {
            "items": [{"id": UUID, "externalId": "c1", "futureField": 42}],
            "result": {"page": {"total": "1"}},
            "newThing": True,
        }
    )
    res = Stub(ok(body)).client().customers.list_customers()
    assert res.items is not None
    assert res.items[0].external_id == "c1"
    payment = billing.BillingPayment.model_validate({"purpose": "BILLING_PAYMENT_PURPOSE_FUTURE"})
    assert payment.purpose == "BILLING_PAYMENT_PURPOSE_FUTURE"


class TestRetries:
    def test_retries_a_read_on_503_with_fresh_signature(self, fast: list[float]) -> None:
        stub = Stub(httpx.Response(503, text="down"), ok())
        stub.client().customers.list_customers()
        assert len(stub.requests) == 2
        a, b = stub.requests
        assert a.content == b.content
        assert a.headers["sm-nonce"] != b.headers["sm-nonce"]
        assert a.headers["sm-signature"] != b.headers["sm-signature"]
        assert fast == [0.25]

    def test_retries_network_errors(self) -> None:
        stub = Stub(httpx.ConnectError("boom"), ok())
        stub.client().customers.list_customers()
        assert len(stub.requests) == 2

    def test_honours_retry_after_on_429(self, fast: list[float]) -> None:
        stub = Stub(
            failure(429, '{"code":"resource_exhausted","message":"slow"}', **{"retry-after": "2"}),
            ok(),
        )
        stub.client().customers.list_customers()
        assert fast == [2.0]

    def test_does_not_retry_a_write_without_a_key(self) -> None:
        stub = Stub(httpx.Response(503, text="down"))
        with pytest.raises(BillingError):
            stub.client().customers.block_customer({"customerId": UUID})
        assert len(stub.requests) == 1

    def test_retries_a_write_with_a_key_and_keeps_it(self) -> None:
        stub = Stub(httpx.Response(503, text="down"), ok())
        stub.client().customers.record_customer_payment(PAYMENT)
        assert len(stub.requests) == 2
        assert stub.requests[0].content == stub.requests[1].content
        assert UUID7.match(json.loads(stub.requests[0].content)["idempotencyKey"])

    def test_raises_after_max_retries(self) -> None:
        stub = Stub(*[httpx.Response(503, text="down")] * 3)
        with pytest.raises(BillingError) as info:
            stub.client(2).customers.list_customers()
        assert info.value.code == "unavailable"
        assert info.value.http_status == 503
        assert len(stub.requests) == 3

    def test_a_network_error_on_a_write_without_a_key_is_raised(self) -> None:
        stub = Stub(httpx.ConnectError("boom"))
        with pytest.raises(BillingError) as info:
            stub.client().customers.unblock_customer({"customerId": UUID})
        assert info.value.code == "unavailable"


class TestErrors:
    def test_rate_limited(self) -> None:
        stub = Stub(
            failure(429, '{"code":"resource_exhausted","message":"slow"}', **{"retry-after": "7"})
        )
        with pytest.raises(RateLimitedError) as info:
            stub.client(0).customers.list_customers()
        assert info.value.retry_after == 7
        assert info.value.http_status == 429

    def test_authentication(self) -> None:
        stub = Stub(failure(401, '{"code":"unauthenticated","message":"apiKeyInvalid"}'))
        with pytest.raises(AuthenticationError):
            stub.client().customers.list_customers()

    def test_validation(self) -> None:
        stub = Stub(failure(400, '{"code":"invalid_argument","message":"bad"}'))
        with pytest.raises(ValidationError):
            stub.client().customers.list_customers()

    def test_reasons(self) -> None:
        def with_reason(reason: str) -> str:
            return json.dumps(
                {
                    "code": "failed_precondition",
                    "message": reason,
                    "details": [
                        {"type": "google.rpc.ErrorInfo", "value": "", "debug": {"reason": reason}}
                    ],
                }
            )

        with pytest.raises(InsufficientFundsError):
            Stub(
                failure(400, with_reason("billingInsufficientFunds"))
            ).client().customers.charge_usage()
        with pytest.raises(IdempotencyConflictError) as info:
            Stub(failure(409, with_reason("billingIdempotencyConflict"))).client(
                0
            ).customers.record_customer_payment(PAYMENT)
        assert info.value.reason == "billingIdempotencyConflict"

    def test_non_json_gateway_error(self) -> None:
        stub = Stub(
            httpx.Response(
                502, text="<html>bad gateway</html>", headers={"content-type": "text/html"}
            )
        )
        with pytest.raises(BillingError) as info:
            stub.client(0).customers.get_customer({"id": UUID})
        assert (info.value.code, info.value.http_status) == ("unavailable", 502)

    def test_requires_credentials(self) -> None:
        with pytest.raises(ValueError):
            BillingClient("", "")


def test_context_manager_closes_own_client() -> None:
    with BillingClient(KEY, SECRET) as client:
        http = client._http
    assert http.is_closed


class TestAsync:
    async def test_retries_and_signs_again(self, fast: list[float]) -> None:
        stub = Stub(httpx.Response(503, text="down"), ok())
        async with stub.aclient() as client:
            await client.customers.list_customers()
        assert len(stub.requests) == 2
        assert stub.requests[0].headers["sm-nonce"] != stub.requests[1].headers["sm-nonce"]
        assert fast == [0.25]

    async def test_write_with_key_is_retried_without_key_is_not(self) -> None:
        stub = Stub(httpx.Response(503, text="down"), ok())
        await stub.aclient().customers.record_customer_payment(PAYMENT)
        assert len(stub.requests) == 2
        stub = Stub(httpx.Response(503, text="down"))
        with pytest.raises(BillingError):
            await stub.aclient().customers.block_customer({"customerId": UUID})
        assert len(stub.requests) == 1

    async def test_errors(self) -> None:
        stub = Stub(
            failure(429, '{"code":"resource_exhausted","message":"slow"}', **{"retry-after": "3"})
        )
        with pytest.raises(RateLimitedError) as info:
            await stub.aclient(0).customers.list_customers()
        assert info.value.retry_after == 3

    async def test_catalog_and_context_manager(self) -> None:
        stub = Stub(ok('{"items":[]}'))
        async with AsyncBillingClient(KEY, SECRET) as client:
            assert client._http.is_closed is False
        res = await stub.aclient().catalog.list_plans()
        assert res.items == []


def pages(
    total: int, size: int
) -> Callable[[billing.ListCustomersRequest], billing.ListCustomersResponse]:
    everything = [billing.Customer(external_id=str(i)) for i in range(total)]

    def list_fn(request: billing.ListCustomersRequest) -> billing.ListCustomersResponse:
        page = request.query.page if request.query and request.query.page else common.Page()
        offset = page.offset or 0
        return billing.ListCustomersResponse(
            items=everything[offset : offset + size],
            result=common.ListResult(page=common.Page(total=total)),
        )

    return list_fn


def test_paginate_offset() -> None:
    list_fn = pages(5, 2)
    seen = [c.external_id for c in paginate(list_fn, billing.ListCustomersRequest())]
    assert seen == ["0", "1", "2", "3", "4"]


async def test_paginate_async_keyset() -> None:
    tokens = {None: ("a", "t1"), "t1": ("b", "t2"), "t2": ("c", None)}
    calls: list[Any] = []

    async def list_fn(request: billing.ListCustomersRequest) -> billing.ListCustomersResponse:
        token = request.query.page.token if request.query and request.query.page else None
        calls.append(token)
        name, nxt = tokens[token]
        return billing.ListCustomersResponse(
            items=[billing.Customer(external_id=name)],
            result=common.ListResult(page=common.Page(next_token=nxt)),
        )

    seen = [c.external_id async for c in paginate_async(list_fn, billing.ListCustomersRequest())]
    assert seen == ["a", "b", "c"]
    assert calls == [None, "t1", "t2"]


def test_catalog_has_three_reads() -> None:
    names = {n for n in dir(BillingClient(KEY, SECRET).catalog) if not n.startswith("_")}
    assert names == {"list_plans", "list_services", "list_top_up_offers"}


def test_omitted_zero_values_read_as_defaults_and_are_not_sent() -> None:
    from smounters_billing.models.rpc.v1.billing import GetCustomerRequest, ListPlansResponse

    assert ListPlansResponse.model_validate({}).items == []
    req = GetCustomerRequest.model_validate({"id": "0190f2a4-5c1e-7000-8000-000000000001"})
    assert req.model_dump(by_alias=True, exclude_none=True, exclude_unset=True) == {"id": req.id}

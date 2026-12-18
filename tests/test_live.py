"""Live scenario against a real stand (dev by default). Skipped without BILLING_API_KEY."""

import os
import time
from decimal import Decimal

import pytest

from smounters_billing import AsyncBillingClient, BillingClient, BillingError, Money, billing
from smounters_billing.transport import uuidv7

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("BILLING_API_KEY"), reason="no BILLING_API_KEY"),
]

API_KEY = os.environ.get("BILLING_API_KEY", "")
SECRET = os.environ.get("BILLING_API_SECRET", "")
BASE_URL = os.environ.get("BILLING_BASE_URL") or "https://api.smounters.com"


def payment_request(customer_id: str, suffix: str) -> billing.RecordCustomerPaymentRequest:
    return billing.RecordCustomerPaymentRequest(
        customer_id=customer_id,
        purpose=billing.BillingPaymentPurpose.BALANCE,
        amount=Money(amount=Decimal("10"), currency="USD"),
        external_id=f"sdk-ci-pay-{suffix}",
        idempotency_key=uuidv7(),
    )


def charge_request(customer_id: str) -> billing.ChargeUsageRequest:
    return billing.ChargeUsageRequest(
        customer_id=customer_id,
        cost=billing.UsageCost(amount=Money(amount=Decimal("1.5"), currency="USD")),
        idempotency_key=uuidv7(),
        external_ref="sdk-ci-charge",
    )


def test_live_sync() -> None:
    suffix = f"python-sync-{int(time.time() * 1000)}"
    with BillingClient(API_KEY, SECRET, base_url=BASE_URL) as client:
        customer_id = ""
        try:
            created = client.customers.create_customer(
                {
                    "customer": {
                        "externalId": f"sdk-ci-{suffix}",
                        "metadata": {"values": {"name": "SDK CI"}},
                    }
                }
            )
            assert created.customer is not None and created.customer.id
            customer_id = str(created.customer.id)

            payment = payment_request(customer_id, suffix)
            first = client.customers.record_customer_payment(payment)
            assert first.payment is not None and first.payment.id
            repeat = client.customers.record_customer_payment(payment)
            assert repeat.payment is not None and repeat.payment.id == first.payment.id

            balance = client.customers.get_customer_balance({"id": customer_id})
            assert balance.balance is not None and balance.balance.available is not None
            assert balance.balance.available.amount == Decimal("10")

            client.customers.charge_usage(charge_request(customer_id))
            after = client.customers.get_customer_balance({"id": customer_id})
            assert after.balance is not None and after.balance.available is not None
            assert after.balance.available.amount == Decimal("8.5")

            transactions = client.customers.list_customer_transactions({"customerId": customer_id})
            assert len(transactions.items or []) >= 2

            with pytest.raises(BillingError) as info:
                client.customers.get_customer({"id": str(uuidv7())})
            assert info.value.code == "not_found"

            client.catalog.list_plans()
        finally:
            if customer_id:
                try:
                    client.customers.delete_customer({"id": customer_id})
                except BillingError as err:
                    print(f"live: cleanup failed (customer {customer_id}): {err}")


async def test_live_async() -> None:
    suffix = f"python-async-{int(time.time() * 1000)}"
    async with AsyncBillingClient(API_KEY, SECRET, base_url=BASE_URL) as client:
        customer_id = ""
        try:
            created = await client.customers.create_customer(
                {
                    "customer": {
                        "externalId": f"sdk-ci-{suffix}",
                        "metadata": {"values": {"name": "SDK CI"}},
                    }
                }
            )
            assert created.customer is not None and created.customer.id
            customer_id = str(created.customer.id)

            payment = payment_request(customer_id, suffix)
            first = await client.customers.record_customer_payment(payment)
            assert first.payment is not None and first.payment.id
            repeat = await client.customers.record_customer_payment(payment)
            assert repeat.payment is not None and repeat.payment.id == first.payment.id

            balance = await client.customers.get_customer_balance({"id": customer_id})
            assert balance.balance is not None and balance.balance.available is not None
            assert balance.balance.available.amount == Decimal("10")

            await client.customers.charge_usage(charge_request(customer_id))
            after = await client.customers.get_customer_balance({"id": customer_id})
            assert after.balance is not None and after.balance.available is not None
            assert after.balance.available.amount == Decimal("8.5")

            transactions = await client.customers.list_customer_transactions(
                {"customerId": customer_id}
            )
            assert len(transactions.items or []) >= 2

            with pytest.raises(BillingError) as info:
                await client.customers.get_customer({"id": str(uuidv7())})
            assert info.value.code == "not_found"

            await client.catalog.list_plans()
        finally:
            if customer_id:
                try:
                    await client.customers.delete_customer({"id": customer_id})
                except BillingError as err:
                    print(f"live: cleanup failed (customer {customer_id}): {err}")

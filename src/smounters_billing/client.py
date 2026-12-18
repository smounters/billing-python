import httpx

from .api import AsyncCatalogApi, AsyncCustomersApi, CatalogApi, CustomersApi
from .transport import DEFAULT_BASE_URL, AsyncTransport, Transport


class BillingClient:
    """Sync client. The secret signs every request: server-side only, never in a browser or an app."""

    def __init__(
        self,
        api_key: str,
        secret: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 3,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client()
        transport = Transport(self._http, api_key, secret, base_url, timeout, max_retries)
        self.customers = CustomersApi(transport)
        self.catalog = CatalogApi(transport)

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "BillingClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class AsyncBillingClient:
    def __init__(
        self,
        api_key: str,
        secret: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 3,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient()
        transport = AsyncTransport(self._http, api_key, secret, base_url, timeout, max_retries)
        self.customers = AsyncCustomersApi(transport)
        self.catalog = AsyncCatalogApi(transport)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> "AsyncBillingClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

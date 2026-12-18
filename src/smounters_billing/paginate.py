from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from typing import Any, Protocol, TypeVar

from .models.rpc.v1 import common

MAX_OFFSET = 10000

Q = TypeVar("Q", bound="_ListRequest")
I_co = TypeVar("I_co", covariant=True)


class _ListRequest(Protocol):
    query: common.ListQuery | None

    def model_copy(self: Q, *, update: Any = None, deep: bool = False) -> Q: ...


class _ListResponse(Protocol[I_co]):
    @property
    def items(self) -> Sequence[I_co] | None: ...

    @property
    def result(self) -> common.ListResult | None: ...


def _step(request: Q, page: common.Page) -> Q:
    return request.model_copy(
        update={"query": (request.query or common.ListQuery()).model_copy(update={"page": page})}
    )


def _next(page: common.Page, count: int, info: common.Page | None) -> common.Page | None:
    """Offset lists (the response has page.total) advance by offset; keyset lists follow next_token."""
    if info is not None and info.total is not None:
        offset = (page.offset or 0) + count
        if count == 0 or offset >= info.total or offset > MAX_OFFSET:
            return None
        return page.model_copy(update={"offset": offset})
    if info is None or not info.next_token:
        return None
    return page.model_copy(update={"token": info.next_token})


def paginate(list_fn: Callable[[Q], _ListResponse[I_co]], request: Q) -> Iterator[I_co]:
    """Every item of a list: `paginate(billing.customers.list_customers, request)`."""
    page = (request.query.page if request.query else None) or common.Page()
    while True:
        response = list_fn(_step(request, page))
        items = response.items or []
        yield from items
        info = response.result.page if response.result else None
        following = _next(page, len(items), info)
        if following is None:
            return
        page = following


async def paginate_async(
    list_fn: Callable[[Q], Awaitable[_ListResponse[I_co]]], request: Q
) -> AsyncIterator[I_co]:
    page = (request.query.page if request.query else None) or common.Page()
    while True:
        response = await list_fn(_step(request, page))
        items = response.items or []
        for item in items:
            yield item
        info = response.result.page if response.result else None
        following = _next(page, len(items), info)
        if following is None:
            return
        page = following

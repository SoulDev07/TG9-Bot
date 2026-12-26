"""Bounded LRU+TTL in-memory cache with negative-caching and stampede protection.

Replaces unbounded ``aiocache.SimpleMemoryCache`` instances so that:
- Cache entries expire lazily on read without scheduling per-key ``loop.call_later`` timers.
- Memory is bounded by ``maxsize`` with O(1) LRU eviction.
- ``None`` values can be cached distinctly from cache misses via the ``MISSING`` sentinel.
- Concurrent misses on the same key coalesce via single-flight ``asyncio.Future`` sharing.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, Final

MISSING: Final[Any] = object()
"""Sentinel distinguishing a cache miss from a cached ``None`` value."""


class BoundedTTLCache[K, V]:
    """Thread-safe (single-event-loop) bounded LRU + lazy-TTL cache."""

    __slots__ = ("_data", "_default_ttl", "_inflight", "_maxsize")

    def __init__(self, *, maxsize: int = 10_000, ttl: float = 300.0) -> None:
        self._maxsize = maxsize
        self._default_ttl = ttl
        self._data: OrderedDict[K, tuple[V, float]] = OrderedDict()
        self._inflight: dict[K, asyncio.Future[Any]] = {}

    def get_sync(self, key: K, default: Any = MISSING) -> Any:
        """Return the cached value if present and unexpired, else ``default``."""
        entry = self._data.get(key)
        if entry is None:
            return default
        value, expires_at = entry
        if time.monotonic() >= expires_at:
            del self._data[key]
            return default
        self._data.move_to_end(key)
        return value

    def set_sync(self, key: K, value: V, *, ttl: float | None = None) -> None:
        """Store ``value`` with a monotonic expiration timestamp and LRU eviction."""
        effective_ttl = self._default_ttl if ttl is None else ttl
        expires_at = time.monotonic() + effective_ttl
        if key in self._data:
            self._data[key] = (value, expires_at)
            self._data.move_to_end(key)
            return
        self._data[key] = (value, expires_at)
        if len(self._data) > self._maxsize:
            self._data.popitem(last=False)

    def delete_sync(self, key: K) -> None:
        """Remove ``key`` from the cache if present."""
        self._data.pop(key, None)

    def clear_sync(self) -> None:
        """Drop all cached entries."""
        self._data.clear()

    async def get(self, key: K, default: Any = None) -> Any:
        """Async-compatible lookup returning ``default`` (``None``) on miss."""
        return self.get_sync(key, default)

    async def set(self, key: K, value: V, *, ttl: float | None = None) -> None:
        """Async-compatible store."""
        self.set_sync(key, value, ttl=ttl)

    async def delete(self, key: K) -> None:
        """Async-compatible delete."""
        self.delete_sync(key)

    async def clear(self) -> None:
        """Async-compatible clear."""
        self.clear_sync()

    async def get_or_load[T](
        self,
        key: K,
        loader: Callable[[], Awaitable[T]],
        *,
        ttl: float | None = None,
        bypass_cache: bool = False,
    ) -> T:
        """Return cached value or coalesce concurrent misses into a single ``loader()`` call.

        When ``bypass_cache`` is True (e.g. inside an uncommitted write transaction), ``loader()``
        is called directly without reading from or writing to the shared cache.
        """
        if bypass_cache:
            return await loader()

        cached = self.get_sync(key)
        if cached is not MISSING:
            return cached  # type: ignore[no-any-return]

        inflight = self._inflight.get(key)
        if inflight is not None:
            return await asyncio.shield(inflight)  # type: ignore[no-any-return]

        loop = asyncio.get_running_loop()
        future: asyncio.Future[T] = loop.create_future()
        self._inflight[key] = future
        try:
            value = await loader()
        except BaseException as exc:
            self._inflight.pop(key, None)
            if not future.done():
                future.set_exception(exc)
            raise
        self._inflight.pop(key, None)
        self.set_sync(key, value, ttl=ttl)  # type: ignore[arg-type]
        if not future.done():
            future.set_result(value)
        return value

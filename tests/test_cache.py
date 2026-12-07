"""Unit tests for BoundedTTLCache and transactional cache consistency."""

from __future__ import annotations

import asyncio

import pytest

from core.cache import MISSING, BoundedTTLCache
from core.db import DatabaseManager, GuildRepository, WarningRepository


class TestBoundedTTLCache:
    def test_lru_eviction_respects_maxsize(self) -> None:
        cache: BoundedTTLCache[str, int] = BoundedTTLCache(maxsize=2, ttl=60.0)
        cache.set_sync("a", 1)
        cache.set_sync("b", 2)
        assert cache.get_sync("a") == 1  # Touch 'a' so 'b' becomes LRU
        cache.set_sync("c", 3)

        assert cache.get_sync("a") == 1
        assert cache.get_sync("b") is MISSING
        assert cache.get_sync("c") == 3

    def test_negative_caching_distinguishes_none_from_missing(self) -> None:
        cache: BoundedTTLCache[str, str | None] = BoundedTTLCache(maxsize=10, ttl=60.0)
        assert cache.get_sync("missing") is MISSING
        cache.set_sync("empty", None)
        assert cache.get_sync("empty") is None

    def test_lazy_ttl_expiration(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now = 100.0
        monkeypatch.setattr("core.cache.time.monotonic", lambda: now)

        cache: BoundedTTLCache[str, str] = BoundedTTLCache(maxsize=10, ttl=5.0)
        cache.set_sync("k", "v")
        assert cache.get_sync("k") == "v"

        now = 105.0
        assert cache.get_sync("k") is MISSING

    async def test_get_or_load_coalesces_concurrent_misses(self) -> None:
        cache: BoundedTTLCache[str, int] = BoundedTTLCache(maxsize=10, ttl=60.0)
        calls = 0

        async def loader() -> int:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return 42

        results = await asyncio.gather(*(cache.get_or_load("k", loader) for _ in range(10)))
        assert results == [42] * 10
        assert calls == 1


class TestTransactionalCacheConsistency:
    async def test_rolled_back_transaction_does_not_poison_cache(self, tmp_path) -> None:
        db = DatabaseManager(str(tmp_path / "test.db"), reader_pool_size=2)
        await db.initialize()
        try:
            guilds = GuildRepository(db)
            warnings = WarningRepository(db)

            await guilds.get_or_create(1, default_prefix="!")
            assert await guilds.get_prefix(1) == "!"
            assert await guilds.is_module_enabled(1, "fun") is True
            assert (await warnings.get_settings(1)).decay_days == 30

            with pytest.raises(RuntimeError, match="boom"):
                async with db.write():
                    await guilds.update_prefix(1, "?")
                    await guilds.set_module_enabled(1, "fun", False)
                    await warnings.set_decay(1, 99)
                    # Inside transaction, reads see uncommitted changes:
                    assert await guilds.get_prefix(1) == "?"
                    assert await guilds.is_module_enabled(1, "fun") is False
                    assert (await warnings.get_settings(1)).decay_days == 99
                    raise RuntimeError("boom")

            # After rollback, caches must still reflect committed state:
            assert await guilds.get_prefix(1) == "!"
            assert await guilds.is_module_enabled(1, "fun") is True
            assert (await warnings.get_settings(1)).decay_days == 30
        finally:
            await db.close()

    async def test_warning_list_copies_prevent_cache_mutation(self, tmp_path) -> None:
        db = DatabaseManager(str(tmp_path / "test.db"), reader_pool_size=2)
        await db.initialize()
        try:
            warnings = WarningRepository(db)
            reasons = await warnings.get_reasons(1)
            reasons.clear()
            assert len(await warnings.get_reasons(1)) > 0

            actions = await warnings.get_actions(1)
            actions.clear()
            assert len(await warnings.get_actions(1)) > 0
        finally:
            await db.close()

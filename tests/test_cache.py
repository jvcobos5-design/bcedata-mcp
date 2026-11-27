# -*- coding: utf-8 -*-
"""Pruebas unitarias para `bcedata_mcp.cache` (TTLCache)."""

from bcedata_mcp.cache import TTLCache


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_cache_stores_and_expires_entries():
    clock = FakeClock()
    cache = TTLCache(clock=clock)
    cache.set("k1", {"valor": 123})
    assert cache.get("k1", ttl=60.0) == {"valor": 123}

    clock.now = 59.9
    assert cache.get("k1", ttl=60.0) == {"valor": 123}

    clock.now = 60.0
    assert cache.get("k1", ttl=60.0) is None


def test_cache_clear_removes_all():
    cache = TTLCache()
    cache.set("a", 1)
    cache.set("b", 2)
    cache.clear()
    assert cache.get("a", ttl=100) is None
    assert cache.get("b", ttl=100) is None

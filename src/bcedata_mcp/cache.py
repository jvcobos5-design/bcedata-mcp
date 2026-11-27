# -*- coding: utf-8 -*-
"""Caché ligera en memoria con expiración por tiempo de vida (TTL)."""

import time
from typing import Any, Callable, Hashable, Optional


class TTLCache:
    """Caché clave/valor en memoria cuyas entradas expiran tras un TTL dado.

    El TTL se suministra en el momento de la lectura (`get`), permitiendo que
    una misma instancia sirva a llamadores con distintas necesidades de retención.
    El reloj (`clock`) es inyectable para facilitar pruebas unitarias deterministas.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._store: dict[Hashable, tuple[float, Any]] = {}

    def get(self, key: Hashable, ttl: float) -> Optional[Any]:
        """Devuelve el valor en caché para 'key', o None si no existe o expiró."""
        entry = self._store.get(key)
        if entry is None:
            return None
        stamp, value = entry
        if self._clock() - stamp >= ttl:
            del self._store[key]
            return None
        return value

    def set(self, key: Hashable, value: Any) -> None:
        """Almacena 'value' bajo 'key' con la marca de tiempo actual."""
        self._store[key] = (self._clock(), value)

    def clear(self) -> None:
        """Elimina todas las entradas de la caché."""
        self._store.clear()

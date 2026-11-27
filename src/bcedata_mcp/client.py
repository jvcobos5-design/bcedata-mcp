# -*- coding: utf-8 -*-
"""Cliente HTTP asíncrono para la API REST pública de BCEData (Banco Central del Ecuador).

Mantiene un único pool de conexiones HTTP compartido (`httpx.AsyncClient`),
limita la concurrencia mediante semáforo, reintenta fallos transitorios con
exponential backoff y almacena resultados de catálogo y metadatos en `TTLCache`.
"""

import asyncio
import json
from typing import Any, Optional, Sequence, Union

import httpx

from .cache import TTLCache
from .config import BCEDATA_API_BASE, CATALOG_TTL, GRID_TTL, META_TTL
from .utils import build_serie_id, decode_id_serie_from_token, normalize_ruta

# Timeouts diferenciados: conexión rápida y lectura generosa para matrices /grid grandes.
DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)

# Máximo de peticiones simultáneas para evitar saturación o 429 en el servidor del BCE.
_MAX_CONCURRENCY = 8

# Códigos HTTP transitorios que ameritan reintento con exponential backoff.
_RETRYABLE_STATUSES = (429, 502, 503, 504)

ParamsType = Union[dict[str, Any], Sequence[tuple[str, Any]], None]


def _cache_key(endpoint: str, params: ParamsType) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Construye una clave hashable canónica para (endpoint, params)."""
    if not params:
        return (endpoint, ())
    if isinstance(params, dict):
        items = tuple(sorted((str(k), str(v)) for k, v in params.items() if v is not None))
    else:
        items = tuple(sorted((str(k), str(v)) for k, v in params if v is not None))
    return (endpoint, items)


class BCEDataClient:
    """Cliente asíncrono para la API JSON de BCEData (`wp-json/bcedata/v1`)."""

    def __init__(
        self,
        base_url: str = BCEDATA_API_BASE,
        max_concurrency: int = _MAX_CONCURRENCY,
        backoff_base: float = 1.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._backoff_base = backoff_base
        self._sem = asyncio.Semaphore(max_concurrency)
        self._http: Optional[httpx.AsyncClient] = None
        self._cache = TTLCache()

    def _get_http_client(self) -> httpx.AsyncClient:
        """Devuelve el cliente httpx compartido, creándolo si no existe o fue cerrado."""
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                timeout=DEFAULT_TIMEOUT,
                follow_redirects=True,
                limits=httpx.Limits(max_connections=16),
                headers={
                    "Accept": "application/json",
                    "User-Agent": "bcedata-mcp/0.1.0 (+https://contenido.bce.fin.ec/bcedata/)",
                },
            )
        return self._http

    async def aclose(self) -> None:
        """Cierra el pool HTTP subyacente si está abierto."""
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()

    async def get(
        self,
        endpoint: str,
        params: ParamsType = None,
        retries: int = 3,
        ttl: float = 0.0,
    ) -> Any:
        """Ejecuta una petición GET contra BCEData con límite de concurrencia, reintentos y caché TTL.

        Args:
            endpoint: Ruta relativa (ej. 'tree', 'bundle/71', 'grid', 'meta', 'search-series').
            params: Parámetros de query string opcionales.
            retries: Número máximo de intentos ante errores 429/502/503/504 o timeouts.
            ttl: Segundos de retención en caché en memoria (0 = sin caché). Solo cachea respuestas no vacías.
        """
        clean_ep = endpoint.lstrip("/")
        if ttl > 0:
            key = _cache_key(clean_ep, params)
            cached = self._cache.get(key, ttl)
            if cached is not None:
                return cached

        url = f"{self._base_url}/{clean_ep}"
        retries = max(1, retries)

        for attempt in range(retries):
            last_attempt = attempt == retries - 1
            try:
                async with self._sem:
                    resp = await self._get_http_client().get(url, params=params or None)
                if resp.status_code in _RETRYABLE_STATUSES and not last_attempt:
                    await asyncio.sleep(self._backoff_base * (2 ** attempt))
                    continue
                resp.raise_for_status()
                data = resp.json()
                if ttl > 0 and data:
                    self._cache.set(_cache_key(clean_ep, params), data)
                return data
            except (httpx.TimeoutException, httpx.ConnectError):
                if last_attempt:
                    raise
                await asyncio.sleep(self._backoff_base * (2 ** attempt))

        raise RuntimeError("BCEDataClient.get: bucle de reintentos finalizado sin resultado")

    # -- Métodos de dominio BCEData --------------------------------------

    async def get_tree(self, ttl: float = CATALOG_TTL) -> list[dict[str, Any]]:
        """Obtiene el árbol jerárquico completo de cuadros de BCEData (`GET /tree`)."""
        resp = await self.get("tree", ttl=ttl)
        return resp if isinstance(resp, list) else []

    async def get_bundle(self, id_grupo: int | str, ttl: float = CATALOG_TTL) -> dict[str, Any]:
        """Obtiene la estructura de frecuencias, unidades, rangos y filas de un cuadro (`GET /bundle/{id_grupo}`)."""
        resp = await self.get(f"bundle/{int(id_grupo)}", ttl=ttl)
        return resp if isinstance(resp, dict) else {}

    async def search_series(self, query: str, limit: int = 100, ttl: float = CATALOG_TTL) -> dict[str, Any]:
        """Busca series transversalmente en todo el catálogo (`GET /search-series`)."""
        resp = await self.get("search-series", params={"q": query, "limit": limit}, ttl=ttl)
        return resp if isinstance(resp, dict) else {"items": [], "truncated": False, "returned": 0}

    async def get_meta(
        self,
        token: str,
        frecuencia: str,
        unidad: str,
        ttl: float = META_TTL,
    ) -> dict[str, Any]:
        """Obtiene la ficha técnica y metodológica de una serie (`GET /meta`)."""
        resp = await self.get(
            "meta",
            params={"token": token, "frecuencia": frecuencia, "unidad": unidad},
            ttl=ttl,
        )
        return resp if isinstance(resp, dict) else {}

    async def get_grid(
        self,
        id_grupo: int | str,
        frecuencia: str,
        unidad: str,
        desde: str,
        hasta: str,
        ttl: float = GRID_TTL,
    ) -> dict[str, Any]:
        """Obtiene la matriz de valores de un cuadro para una frecuencia, unidad y rango de fechas (`GET /grid`)."""
        resp = await self.get(
            "grid",
            params={
                "id_grupo": int(id_grupo),
                "frecuencia": frecuencia,
                "unidad": unidad,
                "desde": desde,
                "hasta": hasta,
            },
            ttl=ttl,
        )
        return resp if isinstance(resp, dict) else {"columns": [], "rows": []}

    async def expand_operation_series(
        self,
        id_grupo: int | str,
        operation_info: Optional[dict[str, Any]] = None,
        ttl: float = CATALOG_TTL,
    ) -> list[dict[str, Any]]:
        """Construye la lista completa y exacta de series (`serie_id` canónico) de un cuadro (`id_grupo`).

        En BCEData:
        - `GET /bundle/{id_grupo}` devuelve `frecuencias`, `unidades` (por frecuencia),
          `range_by_freq` y `rows` (con `tipo="Series"` y `token`).
        - Si una frecuencia tiene UNA sola unidad, todos los tokens del bundle pertenecen a esa unidad.
        - Si una frecuencia tiene MÚLTIPLES unidades (ej. IPC Cuadro 63 con 'Indice' y 'Porcentaje',
          o Balanza Comercial Cuadro 71 con 'Indice', 'Millones de USD' y 'Porcentaje'),
          consulta `/grid` para un único periodo (`maxYm`) por cada unidad en paralelo (y lo cachea con `CATALOG_TTL`)
          para asignar exactamente qué unidad corresponde a cada `token`.
        """
        cache_key = ("expanded_series", str(id_grupo))
        if ttl > 0:
            cached = self._cache.get(cache_key, ttl)
            if cached is not None:
                return list(cached)

        bundle = await self.get_bundle(id_grupo, ttl=ttl)
        if not bundle:
            return []

        ctx = bundle.get("context") or {}
        op_id = str(ctx.get("id_grupo") or id_grupo)
        cod_grupo = str(
            (operation_info or {}).get("codigo")
            or ctx.get("cod_grupo")
            or ""
        ).strip()
        nom_grupo = str(
            (operation_info or {}).get("nombre")
            or ctx.get("nom_alias_grupo")
            or ctx.get("nom_grupo")
            or ""
        ).strip()

        frecuencias: list[str] = bundle.get("frecuencias") or []
        unidades_map: dict[str, list[str]] = bundle.get("unidades") or {}
        range_by_freq: dict[str, dict[str, str]] = bundle.get("range_by_freq") or {}
        default_range: dict[str, str] = bundle.get("range") or {}
        bundle_series_rows = [
            r for r in (bundle.get("rows") or [])
            if isinstance(r, dict) and r.get("tipo") == "Series" and r.get("token")
        ]

        if not bundle_series_rows or not frecuencias:
            return []

        # Para frecuencias con más de una unidad, resolvemos en paralelo qué tokens pertenecen a cada unidad.
        multi_unit_tasks: list[tuple[str, str, Any]] = []
        for freq in frecuencias:
            units = unidades_map.get(freq) or []
            if len(units) > 1:
                f_range = range_by_freq.get(freq) or default_range
                probe_ym = f_range.get("maxYm") or f_range.get("minYm") or "2025-12"
                for unit in units:
                    multi_unit_tasks.append(
                        (
                            freq,
                            unit,
                            self.get_grid(
                                id_grupo=op_id,
                                frecuencia=freq,
                                unidad=unit,
                                desde=probe_ym,
                                hasta=probe_ym,
                                ttl=ttl,
                            ),
                        )
                    )

        token_units_by_freq: dict[tuple[str, str], list[str]] = {}
        if multi_unit_tasks:
            grids = await asyncio.gather(*(t[2] for t in multi_unit_tasks), return_exceptions=True)
            for (freq, unit, _), grid_resp in zip(multi_unit_tasks, grids):
                if isinstance(grid_resp, dict):
                    for r in grid_resp.get("rows") or []:
                        if isinstance(r, dict) and r.get("tipo") == "Series" and r.get("token"):
                            tok = str(r["token"])
                            lst = token_units_by_freq.setdefault((freq, tok), [])
                            if unit not in lst:
                                lst.append(unit)

        expanded: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for freq in frecuencias:
            units = unidades_map.get(freq) or []
            if not units and ctx.get("unidad_grupo"):
                units = [str(ctx["unidad_grupo"])]
            f_range = range_by_freq.get(freq) or default_range
            desde_ym = f_range.get("minYm")
            hasta_ym = f_range.get("maxYm")

            for row in bundle_series_rows:
                token = str(row["token"]).strip()
                if len(units) == 1:
                    applicable_units = units
                else:
                    applicable_units = token_units_by_freq.get((freq, token)) or units

                for unit in applicable_units:
                    s_id = build_serie_id(op_id, freq, unit, token)
                    if s_id in seen_ids:
                        continue
                    seen_ids.add(s_id)
                    id_serie = decode_id_serie_from_token(token)
                    expanded.append({
                        "serie_id": s_id,
                        "id_serie": id_serie,
                        "token": token,
                        "nombre": str(row.get("label") or "").strip(),
                        "ruta": normalize_ruta(row.get("ruta") or row.get("label")),
                        "operacion_id": op_id,
                        "codigo_cuadro": cod_grupo,
                        "nombre_cuadro": nom_grupo,
                        "frecuencia": freq,
                        "unidad": unit,
                        "cobertura_temporal": {
                            "desde": desde_ym,
                            "hasta": hasta_ym,
                        },
                    })

        if ttl > 0 and expanded:
            self._cache.set(cache_key, expanded)
        return expanded


# Instancia global compartida por proceso (un único pool de conexiones y caché).
_default_client = BCEDataClient()


def get_default_client() -> BCEDataClient:
    """Devuelve el cliente BCEData compartido a nivel de proceso."""
    return _default_client


def handle_api_error(e: Exception) -> str:
    """Convierte excepciones HTTP/red en mensajes de error claros y accionables."""
    if isinstance(e, httpx.HTTPStatusError):
        status = e.response.status_code
        if status == 404:
            return (
                "Error 404: Recurso no encontrado en BCEData. "
                "Verifica que el identificador de operación o serie sea válido "
                "usando 'buscar_operaciones_bce' y 'listar_series_bce'."
            )
        if status == 400:
            return (
                "Error 400: Petición inválida a BCEData. "
                "Revisa los parámetros enviados (token, frecuencia, unidad o rango de fechas)."
            )
        if status == 429:
            return "Error 429: Demasiadas peticiones a BCEData. Espera unos segundos antes de reintentar."
        if status >= 500:
            return (
                f"Error {status}: Fallo interno en los servidores de BCEData (Banco Central del Ecuador). "
                "Inténtalo de nuevo más tarde."
            )
        return f"Error HTTP {status}: {e.response.text[:200]}"

    if isinstance(e, httpx.TimeoutException):
        return (
            "Error de tiempo de espera (Timeout): La API de BCEData tardó demasiado en responder. "
            "Inténtalo de nuevo o acota el rango de fechas solicitado."
        )

    if isinstance(e, httpx.ConnectError):
        return (
            "Error de conexión: No se pudo conectar con la API de BCEData (contenido.bce.fin.ec). "
            "Verifica tu conexión a internet."
        )

    if isinstance(e, json.JSONDecodeError):
        return (
            "Error: La API de BCEData devolvió una respuesta que no es JSON válido. "
            "Inténtalo nuevamente."
        )

    return f"Error inesperado ({type(e).__name__}): {str(e)}"

# -*- coding: utf-8 -*-
"""Pruebas unitarias para `bcedata_mcp.client` (BCEDataClient, reintentos, caché y expansión multi-unidad)."""

import asyncio

import httpx
import pytest

from bcedata_mcp.client import BCEDataClient, handle_api_error


def test_client_caches_and_expands_multi_unit_bundle(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def fake_get(self, endpoint, params=None, retries=3, ttl=0.0):
        calls.append((endpoint, dict(params or {})))
        if endpoint == "bundle/71":
            return {
                "context": {
                    "id_grupo": 71,
                    "cod_grupo": "3.2.3",
                    "nom_grupo": "balanza comercial",
                    "nom_alias_grupo": "3.2.3 BALANZA COMERCIAL",
                },
                "frecuencias": ["Mensual"],
                "unidades": {"Mensual": ["Indice", "Millones de USD"]},
                "range_by_freq": {"Mensual": {"minYm": "1990-01", "maxYm": "2026-09"}},
                "rows": [
                    {
                        "tipo": "Series",
                        "token": "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
                        "label": "Total Exportaciones",
                        "ruta": "exportaciones FOB\\total exportaciones",
                    },
                    {
                        "tipo": "Series",
                        "token": "NDE5MzU6N2ZmNmE4MWFlNTE2MmM3Mw",
                        "label": "Índice Exportaciones",
                        "ruta": "indices\\exportaciones",
                    },
                ],
            }
        if endpoint == "grid":
            if params["unidad"] == "Millones de USD":
                return {
                    "columns": ["Sep 2026"],
                    "rows": [{"tipo": "Series", "token": "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl", "values": {"Sep 2026": 3649.26}}],
                }
            if params["unidad"] == "Indice":
                return {
                    "columns": ["Sep 2026"],
                    "rows": [{"tipo": "Series", "token": "NDE5MzU6N2ZmNmE4MWFlNTE2MmM3Mw", "values": {"Sep 2026": 105.4}}],
                }
        raise AssertionError(f"Unexpected endpoint {endpoint}")

    monkeypatch.setattr(BCEDataClient, "get", fake_get)
    client = BCEDataClient(backoff_base=0.0)

    series = asyncio.run(client.expand_operation_series(71))
    assert len(series) == 2
    by_token = {s["token"]: s for s in series}
    assert by_token["MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"]["unidad"] == "Millones de USD"
    assert by_token["NDE5MzU6N2ZmNmE4MWFlNTE2MmM3Mw"]["unidad"] == "Indice"

    # Segunda llamada debe salir de la caché interna de expand_operation_series
    prev_call_count = len(calls)
    series_cached = asyncio.run(client.expand_operation_series(71))
    assert len(series_cached) == 2
    assert len(calls) == prev_call_count


def test_handle_api_error_formats_http_and_network_errors():
    req = httpx.Request("GET", "https://contenido.bce.fin.ec/wp-json/bcedata/v1/tree")
    err_404 = httpx.HTTPStatusError("Not Found", request=req, response=httpx.Response(404, request=req))
    assert "Error 404" in handle_api_error(err_404)

    err_400 = httpx.HTTPStatusError("Bad Request", request=req, response=httpx.Response(400, request=req))
    assert "Error 400" in handle_api_error(err_400)

    err_503 = httpx.HTTPStatusError("Unavailable", request=req, response=httpx.Response(503, request=req))
    assert "Error 503" in handle_api_error(err_503)

    err_timeout = httpx.ReadTimeout("timeout", request=req)
    assert "Timeout" in handle_api_error(err_timeout)

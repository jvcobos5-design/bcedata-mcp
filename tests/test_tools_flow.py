# -*- coding: utf-8 -*-
"""Pruebas integrales de extremo a extremo de las 4 herramientas MCP (`bcedata_mcp.server`).

Verifica sin red (mediante un cliente simulado `FakeBCEClient`):
1. El flujo completo de 4 pasos y la presencia de metadatos de trazabilidad (`source`).
2. El rechazo (`BLOCKED`) de llamadas que saltan pasos o usan IDs inventados.
3. La agrupación (batching) de múltiples series del mismo cuadro en una sola llamada a `/grid`.
4. El aislamiento entre sesiones de distintos clientes.
"""

import asyncio
import json

import pytest

from bcedata_mcp import server
from bcedata_mcp.state import EmptyOperationsRegistry, OperationsCatalog, SessionStore

SAMPLE_TREE = [
    {"num_nivel": 1, "id_grupo": None, "desc_clasificador": "3.  ESTADISTICAS DEL SECTOR EXTERNO"},
    {"num_nivel": 2, "id_grupo": None, "desc_clasificador": "3.2  Balanza de pagos:"},
    {"num_nivel": 3, "id_grupo": 71, "desc_clasificador": "3.2.3  Balanza Comercial - Cifras Mensuales"},
    {"num_nivel": 1, "id_grupo": None, "desc_clasificador": "4.  ESTADISTICAS DEL SECTOR REAL"},
    {"num_nivel": 2, "id_grupo": None, "desc_clasificador": "4.2  Precios, Salarios y Mercado Laboral:"},
    {"num_nivel": 3, "id_grupo": 63, "desc_clasificador": "4.2.1  Índice de Precios al Consumidor"},
]

TOKEN_EXP_TOTAL = "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"
TOKEN_EXP_PETRO = "MzA3NzpmODFmZGE2YzQwYzAzMWE4"
SID_EXP_TOTAL = f"71:Mensual:Millones de USD:{TOKEN_EXP_TOTAL}"
SID_EXP_PETRO = f"71:Mensual:Millones de USD:{TOKEN_EXP_PETRO}"


class FakeBCEClient:
    """Simulador de `BCEDataClient` que registra cada llamada y devuelve datos oficiales de prueba."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    async def get_tree(self, ttl: float = 0) -> list[dict]:
        self.calls.append(("get_tree", ()))
        return SAMPLE_TREE

    async def expand_operation_series(self, id_grupo, operation_info=None, ttl: float = 0) -> list[dict]:
        self.calls.append(("expand_operation_series", (str(id_grupo),)))
        if str(id_grupo) == "71":
            return [
                {
                    "serie_id": SID_EXP_TOTAL,
                    "id_serie": 3076,
                    "token": TOKEN_EXP_TOTAL,
                    "nombre": "Total Exportaciones",
                    "ruta": "exportaciones FOB > total exportaciones",
                    "operacion_id": "71",
                    "codigo_cuadro": "3.2.3",
                    "nombre_cuadro": "Balanza Comercial - Cifras Mensuales",
                    "frecuencia": "Mensual",
                    "unidad": "Millones de USD",
                    "cobertura_temporal": {"desde": "1990-01", "hasta": "2026-09"},
                },
                {
                    "serie_id": SID_EXP_PETRO,
                    "id_serie": 3077,
                    "token": TOKEN_EXP_PETRO,
                    "nombre": "Total Exportaciones Petroleras",
                    "ruta": "exportaciones FOB > total exportaciones petroleras",
                    "operacion_id": "71",
                    "codigo_cuadro": "3.2.3",
                    "nombre_cuadro": "Balanza Comercial - Cifras Mensuales",
                    "frecuencia": "Mensual",
                    "unidad": "Millones de USD",
                    "cobertura_temporal": {"desde": "1990-01", "hasta": "2026-09"},
                },
            ]
        return []

    async def get_meta(self, token: str, frecuencia: str, unidad: str, ttl: float = 0) -> dict:
        self.calls.append(("get_meta", (token, frecuencia, unidad)))
        names = {
            TOKEN_EXP_TOTAL: "Total Exportaciones",
            TOKEN_EXP_PETRO: "Total Exportaciones Petroleras",
        }
        return {
            "nom_serie": names.get(token, "Serie"),
            "definicion": "Valor FOB de exportaciones mensuales",
            "ruta": f"exportaciones FOB\\{names.get(token, 'Serie')}",
            "unidad": unidad,
            "frecuencia": frecuencia,
            "ultimo_valor": "3649.2685",
            "fecha_ultimo_dato": "2026-09-01",
            "cuadro": "3.2.3 balanza comercial - cifras mensuales",
            "fuente": "SENAE, Petroecuador y BCE",
            "sector": "Externo",
            "tipodato": "Flujo",
            "revision": "Provisional",
            "rezago": "45",
            "link": "https://contenido.bce.fin.ec/documentos/metodologia.pdf",
        }

    async def get_grid(self, id_grupo, frecuencia: str, unidad: str, desde: str, hasta: str, ttl: float = 0) -> dict:
        self.calls.append(("get_grid", (str(id_grupo), frecuencia, unidad, desde, hasta)))
        return {
            "columns": ["Jul 2026", "Ago 2026", "Sep 2026"],
            "rows": [
                {
                    "tipo": "Series",
                    "token": TOKEN_EXP_TOTAL,
                    "label": "Total Exportaciones",
                    "values": {"Jul 2026": 3717.92, "Ago 2026": 3509.10, "Sep 2026": 3649.27},
                },
                {
                    "tipo": "Series",
                    "token": TOKEN_EXP_PETRO,
                    "label": "Total Exportaciones Petroleras",
                    "values": {"Jul 2026": 810.50, "Ago 2026": 790.25, "Sep 2026": 825.10},
                },
            ],
        }


@pytest.fixture
def bce(monkeypatch):
    fake = FakeBCEClient()
    monkeypatch.setattr(server, "_client", lambda: fake)
    monkeypatch.setattr(server, "OPERATIONS", OperationsCatalog())
    monkeypatch.setattr(server, "SESSIONS", SessionStore())
    monkeypatch.setattr(server, "EMPTY_OPERATIONS", EmptyOperationsRegistry())
    return fake


def run(coro):
    return json.loads(asyncio.run(coro))


# ---------------------------------------------------------------------------
# Flujo completo exitoso (4 pasos) + batching + trazabilidad
# ---------------------------------------------------------------------------


def test_full_4_step_flow_with_batch_grid_and_source(bce):
    # Paso 1: Buscar operación
    r1 = run(server.buscar_operaciones_bce(query="balanza comercial"))
    assert len(r1["operations"]) == 1
    assert r1["operations"][0]["operacion_id"] == "71"
    assert r1["operations"][0]["codigo"] == "3.2.3"

    # Paso 2: Listar series del cuadro 71
    r2 = run(server.listar_series_bce(operacion_id="71", query="exportaciones"))
    assert r2["operacion_id"] == "71"
    sids = [s["serie_id"] for s in r2["series"]]
    assert SID_EXP_TOTAL in sids and SID_EXP_PETRO in sids

    # Paso 3: Obtener metadatos en lote para las 2 series
    r3 = run(server.obtener_metadatos_serie(series_ids=[SID_EXP_TOTAL, SID_EXP_PETRO]))
    assert r3["total_requested"] == 2
    assert r3["results"][0]["nombre"] == "Total Exportaciones"
    assert r3["results"][0]["cobertura_temporal"]["ultimo_valor"] == 3649.2685

    # Paso 4: Obtener datos en lote para las 2 series (debe hacer UNA sola llamada a get_grid)
    r4 = run(
        server.obtener_datos_bce(
            series_ids=[SID_EXP_TOTAL, SID_EXP_PETRO],
            desde="2026-07",
            hasta="2026-09",
        )
    )
    assert r4["total_requested"] == 2
    grid_calls = [c for c in bce.calls if c[0] == "get_grid"]
    assert len(grid_calls) == 1  # Ambas series comparten cuadro/frecuencia/unidad -> 1 sola petición HTTP

    res_total = r4["results"][0]
    assert res_total["total_observations"] == 3
    assert res_total["observations"][-1] == {
        "periodo": "Sep 2026",
        "fecha": "2026-09",
        "valor": 3649.27,
    }
    source = res_total["source"]
    assert source["institucion"] == "Banco Central del Ecuador (BCE) - BCEData"
    assert source["operacion"]["operacion_id"] == "71"
    assert source["operacion"]["codigo"] == "3.2.3"
    assert source["serie"]["serie_id"] == SID_EXP_TOTAL
    assert source["serie"]["unidad"] == "Millones de USD"
    assert source["url_referencia"] == "https://contenido.bce.fin.ec/bcedata/?id_grupo=71"


# ---------------------------------------------------------------------------
# Pruebas de Guardrails Anti-Alucinaciones (rechazo de pasos omitidos / IDs inventados)
# ---------------------------------------------------------------------------


def test_step2_blocks_when_step1_was_not_called(bce):
    res = run(server.listar_series_bce(operacion_id="71"))
    assert res["error"].startswith("BLOCKED")
    assert res["required_step"] == 1
    assert not any(c[0] == "expand_operation_series" for c in bce.calls)


def test_step2_blocks_operation_not_returned_in_step1(bce):
    run(server.buscar_operaciones_bce(query="balanza comercial"))  # Solo devuelve '71'
    res = run(server.listar_series_bce(operacion_id="63"))         # '63' no fue devuelto en la sesión
    assert res["error"].startswith("BLOCKED")
    assert res["required_step"] == 1


def test_step3_rejects_invented_serie_id(bce):
    run(server.buscar_operaciones_bce(query="balanza comercial"))
    run(server.listar_series_bce(operacion_id="71"))

    invented_id = "71:Mensual:Millones de USD:INVENTED_TOKEN_999"
    res = run(server.obtener_metadatos_serie(series_ids=[invented_id]))
    item = res["results"][0]
    assert item["error"].startswith("BLOCKED")
    assert item["required_step"] == 2
    assert not any(c[0] == "get_meta" for c in bce.calls)


def test_step4_blocks_when_step3_metadata_was_skipped(bce):
    run(server.buscar_operaciones_bce(query="balanza comercial"))
    run(server.listar_series_bce(operacion_id="71"))

    # Llamamos a obtener_datos_bce saltándonos obtener_metadatos_serie
    res = run(server.obtener_datos_bce(series_ids=[SID_EXP_TOTAL], desde="2026-07", hasta="2026-09"))
    item = res["results"][0]
    assert item["error"].startswith("BLOCKED")
    assert item["required_step"] == 3
    assert not any(c[0] == "get_grid" for c in bce.calls)


def test_step4_rejects_invented_serie_id_without_network_call(bce):
    invented_id = "999:Anual:USD:FAKE_TOKEN"
    res = run(server.obtener_datos_bce(series_ids=[invented_id]))
    item = res["results"][0]
    assert item["error"].startswith("BLOCKED")
    assert item["required_step"] == 2
    assert len(bce.calls) == 0


def test_sessions_do_not_share_unlocked_state(bce, monkeypatch):
    run(server.buscar_operaciones_bce(query="balanza comercial"))
    run(server.listar_series_bce(operacion_id="71"))

    # Nueva sesión limpia (otro cliente)
    monkeypatch.setattr(server, "SESSIONS", SessionStore())
    res = run(server.obtener_metadatos_serie(series_ids=[SID_EXP_TOTAL]))
    assert res["results"][0]["error"].startswith("BLOCKED")
    assert res["results"][0]["required_step"] == 2

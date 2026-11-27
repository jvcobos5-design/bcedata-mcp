# -*- coding: utf-8 -*-
"""Servidor MCP oficial de solo lectura para BCEData (Banco Central del Ecuador).

Implementa el flujo guiado de 4 herramientas con guardrails de estado por sesión
(`FlowState` + `SessionStore`), validación de entradas con Pydantic v2, consultas
en lote (batch) asíncronas en paralelo y trazabilidad obligatoria (`source`):

1. `buscar_operaciones_bce(query: str = "")`
2. `listar_series_bce(operacion_id: str | None = None, query: str | None = None)`
3. `obtener_metadatos_serie(series_ids: list[str])`
4. `obtener_datos_bce(series_ids: list[str], desde: str | None = None, hasta: str | None = None)`
"""

import asyncio
import json
import logging
import sys
from typing import Any, Optional

# Configurar logging exclusivamente hacia stderr para no corromper jamás stdout en transporte stdio.
logging.basicConfig(
    stream=sys.stderr,
    level=logging.WARNING,
    format="[%(levelname)s] bcedata-mcp: %(message)s",
)
logger = logging.getLogger("bcedata_mcp")

# Compatibilidad explícita entre MCP SDK v2 (MCPServer) y v1 (FastMCP).
try:
    from mcp.server.mcpserver import Context, MCPServer
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import Context, FastMCP as MCPServer  # type: ignore[no-redef]

from .client import BCEDataClient, get_default_client, handle_api_error
from .config import (
    BCEDATA_PORTAL_URL,
    CATALOG_TTL,
    GRID_TTL,
    HTTP_HOST,
    HTTP_PORT_RAW,
    MCP_TRANSPORT,
    META_TTL,
    instruction_text,
)
from .models import (
    BuscarOperacionesInput,
    ListarSeriesInput,
    ObtenerDatosInput,
    ObtenerMetadatosInput,
)
from .state import EmptyOperationsRegistry, OperationsCatalog, SessionStore
from .utils import (
    build_serie_id,
    decode_id_serie_from_token,
    filter_items,
    normalize_ruta,
    normalize_ym_bound,
    parse_bcedata_period_to_ym,
    parse_serie_id,
    shift_ym_back,
)

__all__ = [
    "mcp",
    "main",
    "buscar_operaciones_bce",
    "listar_series_bce",
    "obtener_metadatos_serie",
    "obtener_datos_bce",
    "OPERATIONS",
    "SESSIONS",
    "EMPTY_OPERATIONS",
]

# ---------------------------------------------------------------------------
# Instancia del servidor MCP y estado compartido
# ---------------------------------------------------------------------------

mcp = MCPServer(
    "bcedata_mcp",
    instructions=instruction_text,
)

# Catálogo de operaciones (público, compartido entre sesiones).
OPERATIONS = OperationsCatalog()
# Almacén de estado de flujo por sesión MCP (LRU).
SESSIONS = SessionStore()
# Registro temporal de operaciones vacías.
EMPTY_OPERATIONS = EmptyOperationsRegistry()


def _client() -> BCEDataClient:
    """Punto de acceso al cliente HTTP (reemplazable con monkeypatch en tests)."""
    return get_default_client()


@mcp.resource("bcedata://instructions")
def get_instructions() -> str:
    """Devuelve el manual de instrucciones oficial de bcedata-mcp."""
    return instruction_text


async def _ensure_operations_catalog() -> list[dict[str, Any]]:
    """Carga el árbol `/tree` de BCEData si el catálogo aún está vacío y devuelve las operaciones."""
    ops = OPERATIONS.all_operations()
    if ops:
        return ops
    tree = await _client().get_tree(ttl=CATALOG_TTL)
    return OPERATIONS.register_tree(tree)


# ---------------------------------------------------------------------------
# Herramienta 1: buscar_operaciones_bce (Paso 1)
# ---------------------------------------------------------------------------


@mcp.tool(
    name="buscar_operaciones_bce",
    annotations={
        "title": "Buscar operaciones y cuadros estadísticos en BCEData",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def buscar_operaciones_bce(
    query: str = "",
    ctx: Optional[Context] = None,
) -> str:
    """
    PASO 1 OBLIGATORIO del flujo de consulta de BCEData (Banco Central del Ecuador).

    CUÁNDO USARLA:
    Usa esta herramienta SIEMPRE EN PRIMER LUGAR cuando el usuario pregunte por cualquier
    cifra, indicador o serie macroeconómica de Ecuador (inflación/IPC, PIB, balanza comercial,
    exportaciones, importaciones, reservas internacionales, liquidez M1/M2, tasas de interés,
    deuda pública o externa, finanzas públicas/SPNF, mercado laboral, petróleo, etc.).
    Nunca respondas cifras desde la memoria del modelo: inicia aquí el flujo.

    PARÁMETROS DE ENTRADA:
    - query (str, opcional, por defecto ""): Palabras clave, código de cuadro (ej. "3.2.3", "4.2.1")
      o siglas (ej. "IPC", "PIB", "balanza comercial", "tasas de interés", "reservas").
      Si se pasa vacío (""), devuelve el catálogo completo de los 81 cuadros estadísticos de BCEData.

    QUÉ DEVUELVE:
    Un objeto JSON con:
    - usage_rules: Reglas de uso obligatorio del servidor.
    - total_operations_catalog: Número total de cuadros en el catálogo de BCEData.
    - query / matches / filter_mode / truncated: Metadatos del filtrado literal tolerante.
    - operations: Lista de cuadros coincidentes con `operacion_id` (ej. "71"), `codigo` ("3.2.3"),
      `nombre`, `sector`, `subtema` y `descripcion`.
    - next_step: Instrucción para llamar al Paso 2 (`listar_series_bce`).
    """
    try:
        params = BuscarOperacionesInput(query=query)
    except Exception as e:
        return json.dumps(
            {"error": f"Parámetros inválidos en buscar_operaciones_bce: {e}"},
            ensure_ascii=False,
            indent=2,
        )

    state = SESSIONS.get_state(ctx)

    try:
        all_ops = await _ensure_operations_catalog()
        if not all_ops:
            return json.dumps(
                {
                    "error": "No se pudo recuperar el catálogo de operaciones de BCEData (/tree).",
                    "next_step": (
                        "No inventes datos ni busques en la web. Reintenta en unos segundos o "
                        "informa que la API de BCEData no está disponible temporalmente."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )

        res = filter_items(all_ops, params.query or None, limit=100, use_description=True)
        # Registrar tanto las operaciones devueltas como, si filter_mode devolvió todo, el conjunto visible.
        state.register_operations(res["items"])

        return json.dumps(
            {
                "usage_rules": instruction_text,
                "total_operations_catalog": res["total_catalog"],
                "query": params.query,
                "matches": res["matches"],
                "filter_mode": res["filter_mode"],
                "truncated": res["truncated"],
                "operations": res["items"],
                "next_step": (
                    "Paso 2: Llama a listar_series_bce pasando un 'operacion_id' válido devuelto "
                    "en esta lista (y opcionalmente un filtro 'query') para obtener las series "
                    "disponibles y sus 'serie_id' exactos."
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    except Exception as e:
        return json.dumps({"error": handle_api_error(e)}, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Herramienta 2: listar_series_bce (Paso 2)
# ---------------------------------------------------------------------------


@mcp.tool(
    name="listar_series_bce",
    annotations={
        "title": "Listar series disponibles en un cuadro o búsqueda de BCEData",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def listar_series_bce(
    operacion_id: str | None = None,
    query: str | None = None,
    ctx: Optional[Context] = None,
) -> str:
    """
    PASO 2 OBLIGATORIO del flujo de consulta de BCEData.

    CUÁNDO USARLA:
    Después de identificar el cuadro/operación en el Paso 1 (`buscar_operaciones_bce`),
    llama a esta herramienta para listar las series disponibles con su `serie_id` canónico
    exacto (`{id_grupo}:{frecuencia}:{unidad}:{token}`), nombre, ruta jerárquica, unidad,
    frecuencia y cobertura temporal (`desde` / `hasta`). Registra los `serie_id` devueltos
    en la whitelist de la sesión actual.

    PARÁMETROS DE ENTRADA:
    - operacion_id (str | None): ID oficial (`operacion_id`, ej. "71" o "63") o código del cuadro
      (ej. "3.2.3" o "4.2.1") devuelto por `buscar_operaciones_bce` en el Paso 1.
    - query (str | None): Término opcional para filtrar las series del cuadro por nombre, ruta,
      unidad o frecuencia (ej. "exportaciones petroleras", "variación anual", "Indice").
      Si `operacion_id` es None, `query` es obligatorio y busca en las operaciones descubiertas en la sesión.

    RESTRICCIÓN DE GUARDRAIL:
    - Requiere haber ejecutado el Paso 1 (`buscar_operaciones_bce`) en la sesión actual.
    - Si se proporciona un `operacion_id` que no fue devuelto en el Paso 1, la llamada es rechazada con `BLOCKED`.
    """
    try:
        params = ListarSeriesInput(operacion_id=operacion_id, query=query)
    except Exception as e:
        return json.dumps(
            {"error": f"Parámetros inválidos en listar_series_bce: {e}"},
            ensure_ascii=False,
            indent=2,
        )

    norm_op_id = params.operacion_id if params.operacion_id else None
    norm_query = params.query if params.query else None

    if norm_op_id is None and norm_query is None:
        return json.dumps(
            {
                "error": (
                    "Parámetros insuficientes en listar_series_bce: debes proporcionar "
                    "al menos 'operacion_id' (recomendado) o 'query'."
                ),
                "required_step": 2,
                "next_step": (
                    "Paso 2: Llama a listar_series_bce indicando el 'operacion_id' obtenido "
                    "en buscar_operaciones_bce (Paso 1)."
                ),
            },
            ensure_ascii=False,
            indent=2,
        )

    state = SESSIONS.get_state(ctx)

    try:
        await _ensure_operations_catalog()
    except Exception:
        pass

    resolved_op, blockage = state.verify_step2_operation(norm_op_id, OPERATIONS)
    if blockage is not None:
        return json.dumps(blockage, ensure_ascii=False, indent=2)

    try:
        # Caso A: Se especificó un operacion_id válido de la sesión -> expandir el cuadro (/bundle + unidades)
        if resolved_op is not None:
            op_id = resolved_op["operacion_id"]
            if EMPTY_OPERATIONS.is_known_empty(op_id):
                return json.dumps(
                    {
                        "operacion_id": op_id,
                        "error": (
                            f"La operación '{op_id}' no devolvió series recientemente. "
                            "No reintentes esta operación; prueba otra operación del catálogo."
                        ),
                    },
                    ensure_ascii=False,
                    indent=2,
                )

            all_series = await _client().expand_operation_series(
                op_id, operation_info=resolved_op, ttl=CATALOG_TTL
            )
            if not all_series:
                EMPTY_OPERATIONS.mark(op_id)
                return json.dumps(
                    {
                        "operacion_id": op_id,
                        "error": f"No se encontraron series publicadas para la operación '{op_id}'.",
                        "next_step": (
                            "No inventes datos. Prueba con otra operación estadística usando "
                            "buscar_operaciones_bce."
                        ),
                    },
                    ensure_ascii=False,
                    indent=2,
                )

            # Registrar todas las series del cuadro en la whitelist de la sesión
            state.register_series(all_series)
            res = filter_items(all_series, norm_query, limit=150, use_description=False)

            return json.dumps(
                {
                    "operacion_id": op_id,
                    "operacion": resolved_op,
                    "query": norm_query,
                    "total_series_in_operation": res["total_catalog"],
                    "matches": res["matches"],
                    "filter_mode": res["filter_mode"],
                    "truncated": res["truncated"],
                    "series": res["items"],
                    "next_step": (
                        "Paso 3: Llama a obtener_metadatos_serie(series_ids=[...]) pasando la lista "
                        "de 'serie_id' seleccionados en UNA SOLA llamada por lote para validar su "
                        "ficha técnica antes de descargar los datos."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )

        # Caso B: Búsqueda transversal por query (`operacion_id` es None, pero Paso 1 ya fue ejecutado)
        assert norm_query is not None
        search_resp = await _client().search_series(norm_query, limit=100, ttl=CATALOG_TTL)
        raw_items = search_resp.get("items") or []

        # Filtrar únicamente series pertenecientes a operaciones ya descubiertas en la sesión (o registrar su contexto)
        # y enriquecer con la cobertura temporal de su cuadro si está disponible.
        series_list: list[dict[str, Any]] = []
        seen_sids: set[str] = set()
        bundle_ranges: dict[str, dict[str, dict[str, str]]] = {}

        candidate_op_ids = sorted(
            {
                str(it.get("id_grupo")).strip()
                for it in raw_items
                if isinstance(it, dict) and it.get("id_grupo") is not None
            }
        )
        # Descargar bundles de los cuadros encontrados en paralelo para conocer su cobertura temporal exacta
        if candidate_op_ids:
            bundles = await asyncio.gather(
                *(_client().get_bundle(oid, ttl=CATALOG_TTL) for oid in candidate_op_ids),
                return_exceptions=True,
            )
            for oid, b_resp in zip(candidate_op_ids, bundles):
                if isinstance(b_resp, dict):
                    bundle_ranges[oid] = b_resp.get("range_by_freq") or {}

        for it in raw_items:
            if not isinstance(it, dict):
                continue
            op_id = str(it.get("id_grupo") or "").strip()
            freq = str(it.get("frecuencia") or "").strip()
            unit = str(it.get("unidad") or "").strip()
            token = str(it.get("token") or "").strip()
            if not (op_id and freq and unit and token):
                continue
            # Solo permitir operaciones que hayan sido descubiertas en el Paso 1 de esta sesión
            if op_id not in state.operations:
                continue

            sid = build_serie_id(op_id, freq, unit, token)
            if sid in seen_sids:
                continue
            seen_sids.add(sid)

            op_meta = OPERATIONS.get(op_id) or state.operations.get(op_id, {})
            f_range = (bundle_ranges.get(op_id) or {}).get(freq) or {}
            entry = {
                "serie_id": sid,
                "id_serie": it.get("id_serie") or decode_id_serie_from_token(token),
                "token": token,
                "nombre": str(it.get("nombre_serie") or "").strip(),
                "ruta": normalize_ruta(it.get("ruta") or it.get("nombre_serie")),
                "operacion_id": op_id,
                "codigo_cuadro": op_meta.get("codigo") or str(it.get("cod_grupo") or ""),
                "nombre_cuadro": op_meta.get("nombre") or str(it.get("nom_grupo") or ""),
                "frecuencia": freq,
                "unidad": unit,
                "cobertura_temporal": {
                    "desde": f_range.get("minYm"),
                    "hasta": f_range.get("maxYm"),
                },
            }
            series_list.append(entry)

        state.register_series(series_list)

        return json.dumps(
            {
                "operacion_id": None,
                "query": norm_query,
                "total_series_found": len(series_list),
                "truncated": bool(search_resp.get("truncated", False)),
                "series": series_list,
                "next_step": (
                    "Paso 3: Llama a obtener_metadatos_serie(series_ids=[...]) pasando los "
                    "'serie_id' seleccionados para validar su ficha técnica oficial."
                ),
            },
            ensure_ascii=False,
            indent=2,
        )

    except Exception as e:
        return json.dumps({"error": handle_api_error(e)}, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Herramienta 3: obtener_metadatos_serie (Paso 3)
# ---------------------------------------------------------------------------


@mcp.tool(
    name="obtener_metadatos_serie",
    annotations={
        "title": "Obtener ficha técnica y metadatos de series de BCEData en lote",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def obtener_metadatos_serie(
    series_ids: list[str],
    ctx: Optional[Context] = None,
) -> str:
    """
    PASO 3 OBLIGATORIO del flujo de consulta de BCEData.

    CUÁNDO USARLA:
    Después de obtener los `serie_id` candidatos en el Paso 2 (`listar_series_bce`),
    llama a esta herramienta pasando la lista de `series_ids` en UNA SOLA llamada por lote
    para validar que existan en la sesión y consultar su ficha técnica oficial en `/meta`
    (fechas inicio/fin, fecha y valor del último dato publicado, periodicidad, unidad,
    definición metodológica, fuente primaria, estado de revisión y URL metodológica).

    PARÁMETROS DE ENTRADA:
    - series_ids (list[str], obligatorio, 1 a 25 elementos): Lista de identificadores canónicos
      `{id_grupo}:{frecuencia}:{unidad}:{token}` devueltos exactamente por `listar_series_bce`.

    RESTRICCIÓN DE GUARDRAIL:
    - Todo `serie_id` que no haya sido devuelto previamente por `listar_series_bce` en la sesión
      actual es rechazado con `BLOCKED` indicando que se debe completar el Paso 2.
    """
    try:
        params = ObtenerMetadatosInput(series_ids=series_ids)
    except Exception as e:
        return json.dumps(
            {"error": f"Parámetros inválidos en obtener_metadatos_serie: {e}"},
            ensure_ascii=False,
            indent=2,
        )

    state = SESSIONS.get_state(ctx)

    async def _fetch_one_meta(raw_sid: str) -> dict[str, Any]:
        sid = raw_sid.strip()
        blockage = state.verify_series_flow(sid, 3)
        if blockage is not None:
            return blockage

        parsed = parse_serie_id(sid)
        if parsed is None:
            return {
                "serie_id": sid,
                "error": (
                    f"BLOCKED: El identificador '{sid}' no tiene el formato canónico "
                    "'{id_grupo}:{frecuencia}:{unidad}:{token}' devuelto por listar_series_bce."
                ),
                "required_step": 2,
                "next_step": "Paso 2: Llama a listar_series_bce y usa el campo 'serie_id' sin modificarlo.",
            }

        s_info = state.series.get(sid, {})
        op_id = parsed["operacion_id"]
        freq = parsed["frecuencia"]
        unit = parsed["unidad"]
        token = parsed["token"]

        try:
            meta_raw = await _client().get_meta(
                token=token, frecuencia=freq, unidad=unit, ttl=META_TTL
            )
        except Exception as e:
            return {
                "serie_id": sid,
                "error": handle_api_error(e),
            }

        op_info = OPERATIONS.get(op_id) or state.operations.get(op_id, {})
        cobertura = s_info.get("cobertura_temporal") or {}

        ultimo_valor_raw = meta_raw.get("ultimo_valor")
        ultimo_valor: Any = ultimo_valor_raw
        if isinstance(ultimo_valor_raw, str) and ultimo_valor_raw.strip():
            try:
                ultimo_valor = float(ultimo_valor_raw)
            except ValueError:
                ultimo_valor = ultimo_valor_raw

        entry = {
            "serie_id": sid,
            "id_serie": s_info.get("id_serie") or decode_id_serie_from_token(token),
            "token": token,
            "nombre": (
                meta_raw.get("nom_serie")
                or meta_raw.get("nombre_serie")
                or s_info.get("nombre")
                or ""
            ),
            "ruta": normalize_ruta(meta_raw.get("ruta") or s_info.get("ruta") or ""),
            "cuadro": {
                "operacion_id": op_id,
                "codigo": op_info.get("codigo") or s_info.get("codigo_cuadro") or "",
                "nombre": (
                    op_info.get("nombre")
                    or s_info.get("nombre_cuadro")
                    or meta_raw.get("cuadro")
                    or ""
                ),
                "sector": meta_raw.get("sector") or op_info.get("sector") or "",
            },
            "unidad": meta_raw.get("unidad") or meta_raw.get("unidad_dato") or unit,
            "periodicidad": meta_raw.get("frecuencia") or meta_raw.get("periodicidad") or freq,
            "cobertura_temporal": {
                "fecha_inicio": cobertura.get("desde"),
                "fecha_fin": cobertura.get("hasta"),
                "fecha_ultimo_dato": meta_raw.get("fecha_ultimo_dato"),
                "ultimo_valor": ultimo_valor,
            },
            "ficha_metodologica": {
                "definicion": meta_raw.get("definicion") or meta_raw.get("descripcion") or "",
                "fuente": meta_raw.get("fuente") or "Banco Central del Ecuador (BCE)",
                "tipo_dato": meta_raw.get("tipodato") or "",
                "revision": meta_raw.get("revision") or "",
                "rezago_dias": meta_raw.get("rezago") or "",
                "anio_base": meta_raw.get("aniobase") or "",
                "manual": meta_raw.get("nombre_manual") or meta_raw.get("manual") or "",
                "fecha_actualizacion": meta_raw.get("fecha_actualiza") or "",
                "url_metodologia": meta_raw.get("link") or "",
                "url_bcedata": BCEDATA_PORTAL_URL.format(id_grupo=op_id),
            },
        }

        state.register_metadata(sid, entry)
        return entry

    try:
        tasks = [_fetch_one_meta(sid) for sid in params.series_ids]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        clean_results = [
            res if not isinstance(res, Exception) else {"error": handle_api_error(res)}
            for res in results
        ]

        return json.dumps(
            {
                "total_requested": len(params.series_ids),
                "results": clean_results,
                "next_step": (
                    "Paso 4: Llama a obtener_datos_bce(series_ids=[...], desde=..., hasta=...) "
                    "con los 'series_ids' validados y el rango de fechas en formato 'YYYY-MM' "
                    "para descargar las observaciones oficiales y su fuente."
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    except Exception as e:
        return json.dumps({"error": handle_api_error(e)}, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Herramienta 4: obtener_datos_bce (Paso 4)
# ---------------------------------------------------------------------------


@mcp.tool(
    name="obtener_datos_bce",
    annotations={
        "title": "Descargar observaciones oficiales de BCEData con trazabilidad de fuente",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def obtener_datos_bce(
    series_ids: list[str],
    desde: str | None = None,
    hasta: str | None = None,
    ctx: Optional[Context] = None,
) -> str:
    """
    PASO 4 OBLIGATORIO del flujo de consulta de BCEData.

    CUÁNDO USARLA:
    Es el paso final para descargar las observaciones cuantitativas oficiales desde BCEData
    para una o varias series previamente listadas en el Paso 2 (`listar_series_bce`) y
    validadas en el Paso 3 (`obtener_metadatos_serie`). Agrupa las peticiones a `/grid`
    por `(id_grupo, frecuencia, unidad)` y las ejecuta en paralelo.

    PARÁMETROS DE ENTRADA:
    - series_ids (list[str], obligatorio, 1 a 25 elementos): Lista de `serie_id` canónicos
      validados en el Paso 3.
    - desde (str | None): Fecha inicial en formato 'YYYY-MM' (ej. '2024-01') o 'YYYY' (ej. '2024').
    - hasta (str | None): Fecha final en formato 'YYYY-MM' (ej. '2026-09') o 'YYYY' (ej. '2026').
      Si se omiten ambos (`desde` y `hasta`), se aplica automáticamente una ventana de los últimos
      12 meses disponibles hasta `maxYm` de cada serie.

    RESTRICCIONES Y TRAZABILIDAD OBLIGATORIA:
    - Si algún `serie_id` no completó el Paso 2 o el Paso 3 en esta sesión, es rechazado con `BLOCKED`.
    - Cada resultado incluye el objeto `source` con nombre oficial de la serie, ID, cuadro/operación,
      unidad de medida, frecuencia, rango de fechas aplicado y URL pública de referencia en BCEData.
      SIEMPRE incluye estos metadatos de fuente en la respuesta final al usuario.
    """
    try:
        params = ObtenerDatosInput(series_ids=series_ids, desde=desde, hasta=hasta)
        norm_desde = normalize_ym_bound(params.desde, is_end=False)
        norm_hasta = normalize_ym_bound(params.hasta, is_end=True)
    except ValueError as ve:
        return json.dumps(
            {"error": str(ve)},
            ensure_ascii=False,
            indent=2,
        )
    except Exception as e:
        return json.dumps(
            {"error": f"Parámetros inválidos en obtener_datos_bce: {e}"},
            ensure_ascii=False,
            indent=2,
        )

    if norm_desde and norm_hasta and norm_desde > norm_hasta:
        return json.dumps(
            {
                "error": (
                    f"Rango de fechas inválido: 'desde' ({norm_desde}) es posterior "
                    f"a 'hasta' ({norm_hasta})."
                )
            },
            ensure_ascii=False,
            indent=2,
        )

    state = SESSIONS.get_state(ctx)

    # 1. Validar guardrails de flujo (Pasos 2 y 3) para cada serie_id y agrupar llamadas a /grid
    results_by_index: dict[int, dict[str, Any]] = {}
    grid_groups: dict[tuple[str, str, str, str, str], list[tuple[int, str, str]]] = {}

    for idx, raw_sid in enumerate(params.series_ids):
        sid = raw_sid.strip()
        blockage = state.verify_series_flow(sid, 4)
        if blockage is not None:
            results_by_index[idx] = blockage
            continue

        parsed = parse_serie_id(sid)
        if parsed is None:
            results_by_index[idx] = {
                "serie_id": sid,
                "error": f"BLOCKED: Formato de 'serie_id' inválido: '{sid}'.",
                "required_step": 2,
                "next_step": "Paso 2: Llama a listar_series_bce para obtener un 'serie_id' válido.",
            }
            continue

        s_info = state.series.get(sid, {})
        m_info = state.metadata.get(sid, {})
        cob_s = s_info.get("cobertura_temporal") or {}
        cob_m = m_info.get("cobertura_temporal") or {}

        min_ym = cob_s.get("desde") or cob_m.get("fecha_inicio") or "2000-01"
        max_ym = cob_s.get("hasta") or cob_m.get("fecha_fin")
        if not max_ym:
            f_ult = str(cob_m.get("fecha_ultimo_dato") or "")
            max_ym = f_ult[:7] if len(f_ult) >= 7 else "2026-12"

        eff_hasta = norm_hasta or max_ym
        if norm_desde is not None:
            eff_desde = norm_desde
        elif norm_hasta is not None:
            eff_desde = shift_ym_back(eff_hasta, 11)
        else:
            # Por defecto: últimos 12 meses disponibles (o desde min_ym si es más reciente)
            eff_desde = max(min_ym, shift_ym_back(eff_hasta, 11))

        if eff_desde > eff_hasta:
            eff_desde = eff_hasta

        group_key = (
            parsed["operacion_id"],
            parsed["frecuencia"],
            parsed["unidad"],
            eff_desde,
            eff_hasta,
        )
        grid_groups.setdefault(group_key, []).append((idx, sid, parsed["token"]))

    # 2. Ejecutar peticiones /grid agrupadas en paralelo
    async def _fetch_grid_group(
        group_key: tuple[str, str, str, str, str],
        members: list[tuple[int, str, str]],
    ) -> None:
        op_id, freq, unit, eff_desde, eff_hasta = group_key
        try:
            grid = await _client().get_grid(
                id_grupo=op_id,
                frecuencia=freq,
                unidad=unit,
                desde=eff_desde,
                hasta=eff_hasta,
                ttl=GRID_TTL,
            )
        except Exception as e:
            err_msg = handle_api_error(e)
            for idx, sid, _ in members:
                results_by_index[idx] = {
                    "serie_id": sid,
                    "error": err_msg,
                }
            return

        columns: list[Any] = grid.get("columns") or []
        rows_by_token: dict[str, dict[str, Any]] = {}
        for r in grid.get("rows") or []:
            if isinstance(r, dict) and r.get("tipo") == "Series" and r.get("token"):
                rows_by_token[str(r["token"]).strip()] = r

        for idx, sid, token in members:
            row = rows_by_token.get(token)
            source = state.build_source(sid, eff_desde, eff_hasta, OPERATIONS)
            if row is None:
                results_by_index[idx] = {
                    "serie_id": sid,
                    "source": source,
                    "error": (
                        f"La serie '{sid}' no devolvió observaciones en el cuadro {op_id} "
                        f"para el rango {eff_desde} a {eff_hasta}."
                    ),
                    "total_observations": 0,
                    "observations": [],
                }
                continue

            raw_values = row.get("values") or {}
            observations: list[dict[str, Any]] = []
            if isinstance(raw_values, dict):
                for col in columns:
                    col_key = str(col)
                    val = raw_values.get(col) if col in raw_values else raw_values.get(col_key)
                    if val is None:
                        continue
                    observations.append(
                        {
                            "periodo": col_key,
                            "fecha": parse_bcedata_period_to_ym(col_key),
                            "valor": val,
                        }
                    )

            results_by_index[idx] = {
                "serie_id": sid,
                "source": source,
                "applied_period": {
                    "desde": eff_desde,
                    "hasta": eff_hasta,
                    "default_applied": (norm_desde is None and norm_hasta is None),
                },
                "total_observations": len(observations),
                "observations": observations,
            }

    if grid_groups:
        await asyncio.gather(
            *(_fetch_grid_group(gk, mems) for gk, mems in grid_groups.items()),
            return_exceptions=True,
        )

    ordered_results = [
        results_by_index.get(i, {"error": "Error interno procesando la petición."})
        for i in range(len(params.series_ids))
    ]

    return json.dumps(
        {
            "total_requested": len(params.series_ids),
            "response_reminder": (
                "OBLIGATORIO: Incluye SIEMPRE la fuente oficial de cada dato en tu respuesta final: "
                "institución (Banco Central del Ecuador - BCEData), cuadro/operación (código, nombre e ID), "
                "serie (nombre exacto, ruta e ID oficial), unidad de medida, frecuencia, rango de fechas "
                "y URL pública de referencia en BCEData."
            ),
            "results": ordered_results,
        },
        ensure_ascii=False,
        indent=2,
    )


# ---------------------------------------------------------------------------
# Punto de entrada CLI (`bcedata-mcp`)
# ---------------------------------------------------------------------------

_TRANSPORTS = {
    "stdio": "stdio",
    "http": "streamable-http",
    "streamable-http": "streamable-http",
}


def main() -> None:
    """Inicia el servidor MCP con el transporte configurado en MCP_TRANSPORT (stdio por defecto)."""
    transport = _TRANSPORTS.get(MCP_TRANSPORT.strip().lower())
    if transport is None:
        raise SystemExit(
            f"MCP_TRANSPORT='{MCP_TRANSPORT}' no es válido: usa 'stdio' o 'http'."
        )
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    try:
        port = int(HTTP_PORT_RAW)
    except ValueError:
        raise SystemExit(
            f"MCP_PORT='{HTTP_PORT_RAW}' no es válido: usa un número de puerto entero."
        ) from None
    mcp.run(transport="streamable-http", host=HTTP_HOST, port=port)


if __name__ == "__main__":
    main()

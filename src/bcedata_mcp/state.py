# -*- coding: utf-8 -*-
"""Control de estado de sesión, catálogo de operaciones y guardrails anti-alucinaciones
para el flujo secuencial de 4 pasos de `bcedata-mcp`.

Replica el diseño de `es-ine/mcp`:
- El servidor IMPONE en código el orden de los pasos: cada herramienta rechaza con `BLOCKED`
  cualquier identificador (`operacion_id` o `serie_id`) que no haya sido descubierto y
  devuelto previamente en la misma sesión MCP.
"""

import re
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Callable, Hashable, Optional

from .cache import TTLCache
from .config import (
    BCEDATA_PORTAL_URL,
    DEFAULT_SESSION_KEY,
    EMPTY_OPERATION_TTL,
    MAX_SESSIONS,
    SESSION_ID_HEADER,
)
from .utils import normalize_ruta

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context

# Expresión regular para separar el código numérico (ej. '1.10.2a', '3.2.3') del título en /tree.
_CODE_DESC_RE = re.compile(r"^\s*(\d+(?:\.\d+)*[a-zA-Z]?)\.?\s+(.*\S)\s*$")


def parse_clasificador_label(desc: Optional[str]) -> tuple[str, str]:
    """Separa 'desc_clasificador' de `/tree` en (codigo, nombre).

    Ejemplo:
        '3.2.3  Balanza Comercial - Cifras Mensuales' -> ('3.2.3', 'Balanza Comercial - Cifras Mensuales')
    """
    text = re.sub(r"\s+", " ", (desc or "").strip())
    m = _CODE_DESC_RE.match(text)
    if m:
        return m.group(1).strip(), m.group(2).strip().rstrip(":")
    return "", text.rstrip(":")


class OperationsCatalog:
    """Registro compartido de las operaciones/cuadros estadísticos de BCEData (`GET /tree`).

    El catálogo es información pública idéntica para todos los clientes, por lo que una
    sola instancia es compartida entre sesiones. Permite resolver operaciones tanto por
    `operacion_id` (`id_grupo`, ej. `'71'`) como por código oficial (ej. `'3.2.3'`).
    """

    def __init__(self) -> None:
        self._by_id: dict[str, dict[str, Any]] = {}
        self._aliases: dict[str, str] = {}

    def register_tree(self, tree_nodes: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        """Procesa los nodos de `GET /tree`, reconstruyendo la jerarquía (sector, subtema)
        y registrando los cuadros hoja/intermedios que poseen `id_grupo` no nulo.
        """
        if not tree_nodes:
            return []

        level_context: dict[int, str] = {}
        registered: list[dict[str, Any]] = []

        for node in tree_nodes:
            if not isinstance(node, dict):
                continue
            nivel = int(node.get("num_nivel") or 1)
            raw_desc = str(node.get("desc_clasificador") or "").strip()
            codigo, nombre = parse_clasificador_label(raw_desc)
            clean_label = f"{codigo} {nombre}".strip() if codigo else nombre

            level_context[nivel] = clean_label
            # Limpiar niveles más profundos al cambiar de rama
            for k in list(level_context.keys()):
                if k > nivel:
                    del level_context[k]

            id_grupo = node.get("id_grupo")
            if id_grupo is None:
                continue

            oid = str(id_grupo).strip()
            sector = level_context.get(1, "")
            subtema = level_context.get(2, "") if nivel > 2 else clean_label
            hierarchy_parts = [p for p in (sector, subtema) if p and p != clean_label]
            hierarchy_str = " > ".join(hierarchy_parts)
            descripcion = (
                f"{clean_label} ({hierarchy_str})" if hierarchy_str else clean_label
            )

            entry = {
                "operacion_id": oid,
                "codigo": codigo,
                "nombre": nombre,
                "sector": sector,
                "subtema": subtema,
                "descripcion": descripcion,
            }
            self._by_id[oid] = entry
            if codigo:
                self._aliases[codigo.upper()] = oid
            registered.append(entry)

        return registered

    def all_operations(self) -> list[dict[str, Any]]:
        """Devuelve todas las operaciones registradas en el orden del árbol oficial."""
        return list(self._by_id.values())

    def resolve(self, operacion_id_or_code: Optional[str]) -> Optional[dict[str, Any]]:
        """Resuelve una operación por `operacion_id` ('71') o código oficial ('3.2.3')."""
        if not operacion_id_or_code:
            return None
        key = str(operacion_id_or_code).strip()
        if key in self._by_id:
            return self._by_id[key]
        oid = self._aliases.get(key.upper())
        return self._by_id.get(oid) if oid else None

    def get(self, operacion_id: Any) -> dict[str, Any]:
        """Devuelve la operación con exactamente ese `operacion_id`, o `{}`."""
        return self._by_id.get(str(operacion_id).strip(), {})


class FlowState:
    """Estado del flujo secuencial de un cliente en una sesión MCP.

    Verifica el cumplimiento estricto de los 4 pasos:
    1. `buscar_operaciones_bce`: registra los `operacion_id` descubiertos.
    2. `listar_series_bce`: exige haber pasado por el Paso 1 y registra los `serie_id` devueltos.
    3. `obtener_metadatos_serie`: exige que cada `serie_id` haya sido registrado en el Paso 2
       y registra su ficha técnica validada.
    4. `obtener_datos_bce`: exige que cada `serie_id` haya pasado por el Paso 2 y el Paso 3.
    """

    def __init__(self) -> None:
        self.step1_completed: bool = False
        self.operations: dict[str, dict[str, Any]] = {}        # operacion_id -> dict operación
        self.series: dict[str, dict[str, Any]] = {}            # serie_id -> resumen serie (Paso 2)
        self.metadata: dict[str, dict[str, Any]] = {}          # serie_id -> ficha técnica (Paso 3)

    # -- Registro de entidades descubiertas en cada paso ------------------

    def register_operations(self, items: Optional[list[dict[str, Any]]]) -> None:
        """Registra las operaciones devueltas en el Paso 1 (`buscar_operaciones_bce`)."""
        self.step1_completed = True
        for it in items or []:
            if not isinstance(it, dict):
                continue
            oid = it.get("operacion_id")
            if oid is not None:
                self.operations[str(oid).strip()] = dict(it)

    def register_series(self, items: Optional[list[dict[str, Any]]]) -> None:
        """Registra las series devueltas en el Paso 2 (`listar_series_bce`)."""
        for it in items or []:
            if not isinstance(it, dict):
                continue
            sid = it.get("serie_id")
            if sid:
                self.series[str(sid).strip()] = dict(it)

    def register_metadata(self, serie_id: str, meta_entry: dict[str, Any]) -> None:
        """Registra la ficha técnica validada en el Paso 3 (`obtener_metadatos_serie`)."""
        if serie_id:
            self.metadata[str(serie_id).strip()] = dict(meta_entry)

    # -- Verificación de secuencia (Stateful Guardrails) ------------------

    def verify_step2_operation(
        self,
        operacion_id: Optional[str],
        catalog: OperationsCatalog,
    ) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
        """Verifica que el Paso 1 se haya ejecutado antes del Paso 2 (`listar_series_bce`).

        Devuelve `(resolved_operation, blockage_error)`.
        - Si se especificó `operacion_id`, resuelve por ID o código y comprueba que
          haya sido devuelto por `buscar_operaciones_bce` en esta sesión.
        - Si no se especificó `operacion_id` (búsqueda por `query`), comprueba que
          `buscar_operaciones_bce` se haya invocado al menos una vez en la sesión.
        """
        if not self.step1_completed:
            return None, {
                "operacion_id": operacion_id,
                "error": (
                    "BLOCKED: No se puede ejecutar el Paso 2 (listar_series_bce) sin haber "
                    "completado primero el Paso 1 (buscar_operaciones_bce) en esta sesión."
                ),
                "required_step": 1,
                "next_step": (
                    "Paso 1: Llama primero a buscar_operaciones_bce(query=...) para descubrir "
                    "las operaciones/cuadros disponibles en BCEData y obtener sus IDs oficiales."
                ),
            }

        if operacion_id is None:
            return None, None

        op = catalog.resolve(operacion_id)
        if op is None or op["operacion_id"] not in self.operations:
            return None, {
                "operacion_id": operacion_id,
                "error": (
                    f"BLOCKED: La operación '{operacion_id}' no proviene de ninguna búsqueda previa "
                    f"con buscar_operaciones_bce en esta sesión. No inventes ni adivines IDs de operación."
                ),
                "required_step": 1,
                "next_step": (
                    "Paso 1: Llama a buscar_operaciones_bce con términos relevantes (o query='' para ver "
                    "todo el catálogo) y utiliza un 'operacion_id' devuelto en la sesión."
                ),
            }

        return op, None

    def verify_series_flow(self, serie_id: str, current_step: int) -> Optional[dict[str, Any]]:
        """Verifica que un `serie_id` haya completado todos los pasos previos a `current_step`.

        - Para `current_step == 3` (`obtener_metadatos_serie`): exige que `serie_id` esté en `self.series` (Paso 2).
        - Para `current_step == 4` (`obtener_datos_bce`): exige que `serie_id` esté en `self.series` (Paso 2)
          y en `self.metadata` (Paso 3).
        """
        sid = str(serie_id).strip()
        checks = [
            (
                2,
                sid not in self.series,
                "listar_series_bce",
                "el serie_id no fue devuelto por listar_series_bce en esta sesión (ID inexistente o no listado)",
                "Paso 2: Llama primero a listar_series_bce(operacion_id=..., query=...) y utiliza exactamente un 'serie_id' devuelto en la lista.",
            ),
            (
                3,
                sid not in self.metadata,
                "obtener_metadatos_serie",
                "los metadatos / ficha técnica de esta serie no han sido consultados ni validados en esta sesión",
                "Paso 3: Llama a obtener_metadatos_serie(series_ids=[...]) pasando este 'serie_id' antes de extraer sus datos.",
            ),
        ]
        for step, missing, tool, reason, next_step_desc in checks:
            if step < current_step and missing:
                return {
                    "serie_id": sid,
                    "error": (
                        f"BLOCKED: No se puede ejecutar el Paso {current_step} sin completar "
                        f"el Paso {step} ({tool}) para la serie '{sid}': {reason}."
                    ),
                    "required_step": step,
                    "next_step": next_step_desc,
                }
        return None

    # -- Construcción del objeto obligatorio de trazabilidad (`source`) ---

    def build_source(
        self,
        serie_id: str,
        desde: str,
        hasta: str,
        catalog: OperationsCatalog,
    ) -> dict[str, Any]:
        """Construye el objeto `source` con trazabilidad completa oficial de BCEData."""
        sid = str(serie_id).strip()
        s_info = self.series.get(sid, {})
        m_info = self.metadata.get(sid, {})
        ficha = m_info.get("ficha_metodologica") or {}

        op_id = str(s_info.get("operacion_id") or (m_info.get("cuadro") or {}).get("operacion_id") or "")
        op = catalog.get(op_id) or self.operations.get(op_id, {})

        unidad = m_info.get("unidad") or s_info.get("unidad") or ""
        frecuencia = m_info.get("periodicidad") or s_info.get("frecuencia") or ""
        nombre_serie = m_info.get("nombre") or s_info.get("nombre") or ""
        ruta = normalize_ruta(m_info.get("ruta") or s_info.get("ruta") or "")

        return {
            "institucion": "Banco Central del Ecuador (BCE) - BCEData",
            "operacion": {
                "operacion_id": op_id,
                "codigo": op.get("codigo") or s_info.get("codigo_cuadro") or "",
                "nombre": op.get("nombre") or s_info.get("nombre_cuadro") or "",
                "sector": op.get("sector") or (m_info.get("cuadro") or {}).get("sector") or "",
            },
            "serie": {
                "serie_id": sid,
                "id_serie": m_info.get("id_serie") or s_info.get("id_serie"),
                "token": m_info.get("token") or s_info.get("token"),
                "nombre": nombre_serie,
                "ruta": ruta,
                "unidad": unidad,
                "frecuencia": frecuencia,
                "fuente_primaria": ficha.get("fuente") or "Banco Central del Ecuador (BCE)",
            },
            "cobertura_temporal": s_info.get("cobertura_temporal") or {
                "desde": (m_info.get("cobertura_temporal") or {}).get("fecha_inicio"),
                "hasta": (m_info.get("cobertura_temporal") or {}).get("fecha_fin"),
            },
            "applied_filters": {
                "desde": desde,
                "hasta": hasta,
                "frecuencia": frecuencia,
                "unidad": unidad,
            },
            "url_referencia": BCEDATA_PORTAL_URL.format(id_grupo=op_id) if op_id else "https://contenido.bce.fin.ec/bcedata/",
            "url_metodologia": ficha.get("url_metodologia") or "",
        }


class SessionStore:
    """Almacena un `FlowState` por sesión MCP con desalojo LRU de sesiones antiguas."""

    def __init__(
        self,
        max_sessions: int = MAX_SESSIONS,
        header_name: str = SESSION_ID_HEADER,
    ) -> None:
        self._max_sessions = max_sessions
        self._header_name = header_name
        self._sessions: "OrderedDict[str, FlowState]" = OrderedDict()

    def _session_key(self, ctx: Optional["Context"]) -> str:
        if ctx is None:
            return DEFAULT_SESSION_KEY
        try:
            headers = ctx.headers
        except Exception:
            return DEFAULT_SESSION_KEY
        if not headers:
            return DEFAULT_SESSION_KEY
        return headers.get(self._header_name) or DEFAULT_SESSION_KEY

    def get_state(self, ctx: Optional["Context"] = None) -> FlowState:
        """Devuelve el `FlowState` correspondiente a la sesión de la petición actual."""
        key = self._session_key(ctx)
        state = self._sessions.get(key)
        if state is None:
            state = self._sessions[key] = FlowState()
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)
        else:
            self._sessions.move_to_end(key)
        return state

    def clear(self) -> None:
        """Limpia todas las sesiones (útil en pruebas unitarias)."""
        self._sessions.clear()


class EmptyOperationsRegistry:
    """Recuerda temporalmente operaciones que no devolvieron series para evitar bucles de reintento."""

    def __init__(
        self,
        ttl: float = EMPTY_OPERATION_TTL,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl
        self._cache = TTLCache(clock)

    def mark(self, key: Hashable) -> None:
        self._cache.set(key, True)

    def is_known_empty(self, key: Hashable) -> bool:
        return self._cache.get(key, self._ttl) is not None

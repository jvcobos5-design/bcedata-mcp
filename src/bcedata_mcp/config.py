# -*- coding: utf-8 -*-
"""Configuración y constantes compartidas del servidor MCP de BCEData."""

import importlib.resources
import os
from pathlib import Path

# Transporte MCP: "stdio" (por defecto) o "http" (streamable-http).
MCP_TRANSPORT = os.getenv("MCP_TRANSPORT", "stdio")
HTTP_HOST = os.getenv("MCP_HOST", "0.0.0.0")
HTTP_PORT_RAW = os.getenv("MCP_PORT", "8000")

# URL base de la API REST pública de BCEData (Banco Central del Ecuador).
BCEDATA_API_BASE = os.getenv(
    "BCEDATA_API_BASE",
    "https://contenido.bce.fin.ec/wp-json/bcedata/v1",
)

# Plantilla de URL pública de referencia del portal BCEData para un cuadro estadístico.
BCEDATA_PORTAL_URL = "https://contenido.bce.fin.ec/bcedata/?id_grupo={id_grupo}"

# Tiempos de vida (TTL) en segundos para la caché en memoria.
CATALOG_TTL = 6 * 3600       # 6 horas para el árbol de operaciones (/tree) y estructura (/bundle)
META_TTL = 2 * 3600          # 2 horas para fichas técnicas (/meta)
GRID_TTL = 15 * 60           # 15 minutos para matrices de datos (/grid)
EMPTY_OPERATION_TTL = 15 * 60

# Número máximo de sesiones MCP mantenidas en memoria (política LRU).
MAX_SESSIONS = 1000
SESSION_ID_HEADER = "mcp-session-id"
DEFAULT_SESSION_KEY = "default"

_FALLBACK_INSTRUCTIONS = (
    "Utiliza siempre las herramientas oficiales de bcedata-mcp en orden secuencial "
    "(1. buscar_operaciones_bce -> 2. listar_series_bce -> 3. obtener_metadatos_serie -> 4. obtener_datos_bce) "
    "para consultar cifras del Banco Central del Ecuador (BCEData). Nunca respondas cifras de memoria."
)


def load_instructions() -> str:
    """Carga el manual de instrucciones enviado al cliente MCP."""
    try:
        return (
            importlib.resources.files("bcedata_mcp")
            .joinpath("Resources", "bcedata_mcp_instructions.md")
            .read_text(encoding="utf-8")
        )
    except Exception:
        try:
            project_root = Path(__file__).resolve().parents[2]
            path = project_root / "Resources" / "bcedata_mcp_instructions.md"
            return path.read_text(encoding="utf-8")
        except Exception:
            return _FALLBACK_INSTRUCTIONS


instruction_text = load_instructions()

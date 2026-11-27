<div align="center">

# BCEData MCP (`bcedata-mcp`)

**Estadísticas oficiales del Banco Central del Ecuador (BCEData), directamente desde la fuente, para cualquier asistente de IA.**

Un servidor del [Model Context Protocol (MCP)](https://modelcontextprotocol.io) para la API REST pública de **[BCEData](https://contenido.bce.fin.ec/bcedata/)** (Banco Central del Ecuador), inspirado en la arquitectura y los guardrails anti-alucinaciones de [`es-ine/mcp`](https://github.com/es-ine/mcp).

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-server-6E56CF)](https://modelcontextprotocol.io)
![Transport](https://img.shields.io/badge/transport-stdio%20%7C%20Streamable%20HTTP-0A7EA4)
![Read-only](https://img.shields.io/badge/tools-read--only-lightgrey.svg)

</div>

---

## Por qué usarlo

- **Datos reales, cero memoria:** Ninguna cifra proviene de la memoria del LLM; toda observación se consulta en tiempo real contra la API oficial de BCEData (`https://contenido.bce.fin.ec/wp-json/bcedata/v1`) con caché TTL en memoria.
- **Camino guiado y anti-alucinaciones (Stateful Guardrails):** El servidor impone en código una secuencia estricta de 4 pasos por sesión (`FlowState` + `SessionStore`). Si el modelo omite un paso o intenta usar un `operacion_id` o `serie_id` inventado que no haya sido devuelto previamente en la sesión actual, el servidor rechaza la petición con `BLOCKED` e indica qué herramienta llamar primero.
- **Trazabilidad obligatoria:** Cada serie extraída devuelve un objeto `source` estructurado con la institución (`Banco Central del Ecuador (BCE) - BCEData`), el cuadro oficial (`operacion_id`, código, nombre, sector), la serie (`serie_id`, `id_serie`, `token`, nombre, ruta jerárquica, unidad, frecuencia, fuente primaria), los filtros aplicados y la URL pública de referencia en BCEData.
- **Alcance puro de datos y consultas en lote (batch):** Resuelve múltiples series simultáneamente en paralelo (`asyncio.gather` con semáforo de concurrencia y agrupación por cuadro en `/grid`), dejando cualquier cálculo derivado del lado del cliente o agente.

---

## Instalación y ejecución local con `uv`

**Requisitos:** Python 3.11+ y [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/jvcobos5-design/bcedata-mcp.git
cd bcedata-mcp
uv sync
uv run bcedata-mcp
```

*(El servidor escucha peticiones JSON-RPC por `stdin`/`stdout` y envía cualquier diagnóstico únicamente a `stderr`).*

---

## Registro en Clientes MCP

En los ejemplos siguientes, reemplaza `"/ruta/absoluta/a/bcedata-mcp"` por la ruta absoluta donde clonaste el repositorio.

> **Nota para Windows:** En los archivos JSON puedes usar barras normales (`"C:/ruta/absoluta/a/bcedata-mcp"`) o barras invertidas dobles (`"C:\\ruta\\absoluta\\a\\bcedata-mcp"`).

### 1. Antigravity, Windsurf, Claude Desktop y Gemini CLI (Archivo JSON)

Agrega el siguiente bloque dentro de `"mcpServers"` en el archivo de configuración de tu cliente y reinícialo:

```json
{
  "mcpServers": {
    "bcedata": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ruta/absoluta/a/bcedata-mcp",
        "bcedata-mcp"
      ]
    }
  }
}
```

| Cliente | Archivo de configuración |
| --- | --- |
| **Antigravity (Windows)** | `%USERPROFILE%\.gemini\antigravity\mcp_config.json` |
| **Antigravity (macOS / Linux)** | `~/.gemini/antigravity/mcp_config.json` |
| **Claude Desktop (Windows)** | `%APPDATA%\Claude\claude_desktop_config.json` |
| **Claude Desktop (macOS)** | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| **Windsurf** | `~/.codeium/windsurf/mcp_config.json` |
| **Gemini CLI** | `~/.gemini/settings.json` |

### 2. Claude Code (Línea de comandos)

Registra el servidor directamente desde la terminal con:

```bash
claude mcp add bcedata -- uv run --directory "/ruta/absoluta/a/bcedata-mcp" bcedata-mcp
```

---

## Herramientas MCP y Flujo Secuencial Obligatorio

El servidor expone **4 herramientas de solo lectura** que deben invocarse en orden estricto:

| Paso | Herramienta | Descripción |
| :---: | --- | --- |
| **1** | `buscar_operaciones_bce(query: str = "")` | Busca en el catálogo de los **81 cuadros estadísticos** de BCEData (`/tree`) por palabras clave, siglas (`IPC`, `PIB`, `M1`, `M2`, `SPNF`, `FOB`) o código (`3.2.3`, `4.2.1`). Registra los `operacion_id` descubiertos en la sesión. |
| **2** | `listar_series_bce(operacion_id: str \| None, query: str \| None)` | Lista las series del cuadro (`/bundle/{id_grupo}` + resolución exacta de unidades) o busca transversalmente (`/search-series`), devolviendo el **`serie_id` canónico** (`{id_grupo}:{frecuencia}:{unidad}:{token}`), nombre, ruta, unidad, frecuencia y cobertura temporal. Registra los `serie_id` en la whitelist de la sesión. |
| **3** | `obtener_metadatos_serie(series_ids: list[str])` | Valida que cada `serie_id` exista en la whitelist del Paso 2 y descarga en paralelo su ficha técnica y metodológica oficial (`/meta`): definición, fuente primaria, periodicidad, unidad, último dato disponible y enlace al manual metodológico. |
| **4** | `obtener_datos_bce(series_ids: list[str], desde: str \| None, hasta: str \| None)` | Exige haber completado los Pasos 2 y 3 para cada `serie_id`, agrupa las series por cuadro/frecuencia/unidad para consultar `/grid` en paralelo y devuelve las observaciones limpias (`periodo`, `fecha`, `valor`) junto con el bloque obligatorio `source`. |

```mermaid
sequenceDiagram
    participant A as Asistente / Agente IA
    participant S as Servidor bcedata-mcp
    participant B as API BCEData (BCE)

    Note over A,S: Paso 1 · Descubrir cuadro / operación
    A->>S: buscar_operaciones_bce(query="balanza comercial")
    S->>B: GET /tree
    B-->>S: Árbol de 81 cuadros estadísticos
    S-->>A: Cuadro 71 ("3.2.3 Balanza Comercial - Cifras Mensuales")

    Note over A,S: Paso 2 · Listar series y registrar whitelist
    A->>S: listar_series_bce(operacion_id="71", query="exportaciones")
    S->>B: GET /bundle/71 (+ mapeo de unidades)
    S-->>A: serie_id = "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"

    Note over A,S: Paso 3 · Validar ficha técnica y metodológica
    A->>S: obtener_metadatos_serie(series_ids=[serie_id])
    S->>B: GET /meta?token=...&frecuencia=Mensual&unidad=Millones de USD
    S-->>A: Definición oficial, fuente primaria, cobertura y último valor

    Note over A,S: Paso 4 · Extraer observaciones oficiales + source
    A->>S: obtener_datos_bce(series_ids=[serie_id], desde="2026-01", hasta="2026-09")
    S->>B: GET /grid?id_grupo=71&frecuencia=Mensual&unidad=Millones de USD&desde=2026-01&hasta=2026-09
    S-->>A: Observaciones limpias + objeto source con URL pública de BCEData
```

---

## Catálogo de cuadros y series disponibles

El catálogo oficial de **BCEData** indexado en vivo contiene actualmente **81 cuadros estadísticos** y **3.742 series oficiales** publicadas por el Banco Central del Ecuador en los cuatro sectores macroeconómicos (Monetario y Financiero, Finanzas Públicas, Sector Externo y Sector Real).

### Cómo leer las tablas

- **ID**: identificador interno del cuadro en la API de BCEData (`operacion_id`, p. ej. `71`).
- **Código**: numeración jerárquica oficial del cuadro en BCEData (p. ej. `3.2.3`).
- **Sector / Subtema**: rama económica dentro del árbol oficial del BCE.
- **Nombre**: título oficial del cuadro tal como lo publica el Banco Central del Ecuador.

👉 Consulta el índice completo de los **81 cuadros** y el desglose desplegable de las **3.742 series** (con su `serie_id` canónico, nombre, ruta, unidad de medida y frecuencia) en **[`CATALOGO.md`](./CATALOGO.md)**.

Para regenerar el catálogo en cualquier momento contra la API en vivo de BCEData:

```bash
uv run --no-sync python scripts/generar_catalogo.py
```

---

## Ejemplos de Consultas

- *"¿Cuáles fueron las exportaciones totales y petroleras de Ecuador entre enero y septiembre de 2026 según BCEData?"*
- *"Consulta en BCEData la evolución del Índice de Precios al Consumidor (IPC general y variación anual) en los últimos 12 meses."*
- *"Extrae las series de Reservas Internacionales y Liquidez Total (M2) del Banco Central del Ecuador para 2025 y 2026 con su ficha metodológica."*
- *"Muéstrame las cifras anuales del Producto Interno Bruto (PIB) por enfoque del gasto publicadas en BCEData."*

---

## Estructura del Proyecto y Pruebas

```text
bcedata-mcp/
├── .gitignore
├── .python-version
├── PLAN.md
├── pyproject.toml
├── README.md
├── Resources/
│   └── bcedata_mcp_instructions.md
├── src/
│   └── bcedata_mcp/
│       ├── __init__.py
│       ├── cache.py          # Caché en memoria con expiración TTL y reloj inyectable
│       ├── client.py         # Cliente HTTP asíncrono (httpx), semáforo, backoff y expansión multi-unidad
│       ├── config.py         # Constantes, URLs de BCEData, TTLs y carga de instrucciones
│       ├── models.py         # Modelos Pydantic v2 para validación de entradas
│       ├── server.py         # Servidor MCP, registro de las 4 herramientas y CLI main()
│       ├── state.py          # OperationsCatalog, FlowState, SessionStore y guardrails BLOCKED
│       └── utils.py          # Filtrado literal tolerante a tildes/raíces y parseo de periodos
└── tests/
    ├── conftest.py
    ├── test_cache.py
    ├── test_client.py
    ├── test_models.py
    ├── test_state.py
    ├── test_tools_flow.py
    └── test_utils.py
```

Para ejecutar la suite de pruebas unitarias con `pytest`:

```bash
uv run pytest -v
```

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

## Guía de Instalación y Conexión Paso a Paso

Sigue estos 4 pasos sencillos para tener `bcedata-mcp` listo y conectado a tu cliente de IA.

### Paso 1 — Instalar prerrequisitos (`git` y `uv`)

Necesitas tener instalado [Git](https://git-scm.com/) y [`uv`](https://docs.astral.sh/uv/) (el gestor ultra-rápido de paquetes para Python).

- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **macOS / Linux (Terminal):**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

> 💡 **No necesitas instalar Python manualmente:** `uv` descarga y gestiona automáticamente Python 3.11+ en un entorno aislado sin alterar tu sistema.

---

### Paso 2 — Descargar el proyecto e instalar dependencias

Abre una terminal y clona el repositorio:

```bash
git clone https://github.com/jvcobos5-design/bcedata-mcp.git
cd bcedata-mcp
uv sync
```

`uv sync` creará el entorno virtual e instalará todas las dependencias necesarias en cuestión de segundos.

> 📍 **Obtén la ruta absoluta de la carpeta:**  
> La necesitarás en el siguiente paso. Estando dentro de `bcedata-mcp`, ejecuta:
> - En **PowerShell / macOS / Linux**: `pwd`
> - En **Símbolo del sistema (CMD)**: `cd`
>
> *(Ejemplo en Windows: `C:\Users\tu-usuario\bcedata-mcp` | En macOS/Linux: `/Users/tu-usuario/bcedata-mcp`)*

> ℹ️ **¿Debo dejar una terminal abierta? No.**  
> Los clientes MCP (Antigravity, Claude Desktop, Windsurf, etc.) gestionan y arrancan el proceso en segundo plano cada vez que lo necesitan.
>
> <details>
> <summary>🔍 Solo para pruebas manuales o diagnóstico</summary>
>
> Si deseas comprobar manualmente que el servidor responde por `stdio`, puedes ejecutar:
> ```bash
> uv run bcedata-mcp
> ```
> *(El proceso esperará mensajes JSON-RPC por entrada estándar. Puedes cerrarlo con `Ctrl + C`).*
> </details>

---

### Paso 3 — Conectar con tu cliente MCP (Antigravity, Claude Desktop, Windsurf, Gemini CLI, Claude Code)

Ubica el archivo de configuración correspondiente a tu cliente:

| Cliente | Sistema Operativo | Archivo de configuración |
| --- | --- | --- |
| **Antigravity** | Windows | `%USERPROFILE%\.gemini\antigravity\mcp_config.json` |
| **Antigravity** | macOS / Linux | `~/.gemini/antigravity/mcp_config.json` |
| **Claude Desktop** | Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| **Claude Desktop** | macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| **Windsurf** | Todos | `~/.codeium/windsurf/mcp_config.json` |
| **Gemini CLI** | Todos | `~/.gemini/settings.json` |

#### A. Si el archivo aún no existe (o está vacío)
Crea el archivo y pega la estructura completa con la ruta donde clonaste el proyecto:

**En Windows:**
```json
{
  "mcpServers": {
    "bcedata": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "C:/Users/tu-usuario/bcedata-mcp",
        "bcedata-mcp"
      ]
    }
  }
}
```
*(Nota en Windows: Puedes usar barras normales `/` como en el ejemplo o barras invertidas dobles `\\`, p. ej. `"C:\\Users\\tu-usuario\\bcedata-mcp"`).*

**En macOS / Linux:**
```json
{
  "mcpServers": {
    "bcedata": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/Users/tu-usuario/bcedata-mcp",
        "bcedata-mcp"
      ]
    }
  }
}
```

#### B. Si ya tienes otros servidores configurados
Solo agrega el bloque `"bcedata"` dentro del objeto `"mcpServers"` existente, recordando separarlo con una coma del servidor anterior:

```json
{
  "mcpServers": {
    "otro-servidor": {
      "command": "..."
    },
    "bcedata": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "C:/Users/tu-usuario/bcedata-mcp",
        "bcedata-mcp"
      ]
    }
  }
}
```

#### C. Claude Code (Línea de comandos)
Si usas Claude Code, puedes registrarlo directamente con un solo comando en tu terminal:

```bash
claude mcp add bcedata -- uv run --directory "/ruta/absoluta/a/bcedata-mcp" bcedata-mcp
```

---

### Paso 4 — Reiniciar y verificar que funciona

1. **Cierra por completo la aplicación:** Asegúrate de cerrar la ventana y salir del proceso (en Windows, comprueba que no quede minimizado en la bandeja del sistema junto al reloj).
2. **Vuelve a abrir tu cliente MCP.**
3. **Envía un prompt de prueba para confirmar la conexión:**
   > *"¿Qué herramientas de BCEData tienes disponibles? Busca el último dato de la Balanza Comercial de Ecuador."*

El asistente detectará las 4 herramientas de `bcedata-mcp` (`buscar_operaciones_bce`, `listar_series_bce`, `obtener_metadatos_serie`, `obtener_datos_bce`) y responderá con datos oficiales en tiempo real desde BCEData.

---

## Solución de problemas frecuentes (Troubleshooting)

- **`uv` no se reconoce como comando en Windows:**
  - Si tu cliente MCP reporta que no encuentra `uv`, abre PowerShell y ejecuta `where.exe uv` para localizar la ruta completa de instalación (habitualmente `C:\Users\<tu-usuario>\.local\bin\uv.exe`).
  - En tu archivo de configuración, sustituye `"command": "uv"` por la ruta absoluta usando barras normales:
    ```json
    "command": "C:/Users/tu-usuario/.local/bin/uv.exe"
    ```
- **Error de JSON inválido (`SyntaxError` o fallo al cargar configuración):**
  - Asegúrate de **no dejar una coma sobrante** (`trailing comma`) después del último elemento de una lista o diccionario.
  - Verifica que en Windows no hayas usado barras invertidas simples (`\`). Debes usar siempre `/` o `\\`.
- **El cliente no muestra las herramientas:**
  - Verifica que la ruta indicada en `--directory` sea la carpeta exacta donde clonaste el proyecto (la que contiene `pyproject.toml`).
  - Confirma que ejecutaste `uv sync` dentro de esa carpeta antes de conectar el cliente.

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

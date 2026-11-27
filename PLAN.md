# Plan de Arquitectura y Diseño: `bcedata-mcp`

## 1. Resumen Ejecutivo

`bcedata-mcp` es un servidor MCP (Model Context Protocol) local de solo lectura para consultar, validar y extraer estadísticas macroeconómicas oficiales del **Banco Central del Ecuador (BCE)** publicadas en el portal **BCEData** (`https://contenido.bce.fin.ec/bcedata/`).

Replica los principios arquitectónicos y de ingeniería del repositorio oficial **`es-ine/mcp`** (`mcp-main`):
1. **Datos reales, cero memoria:** Extracción en tiempo real contra la API REST oficial (`https://contenido.bce.fin.ec/wp-json/bcedata/v1`) con caché TTL en memoria (`TTLCache`) para catálogos y metadatos.
2. **Camino guiado y anti-alucinaciones (Stateful Guardrails):** Control estricto del flujo secuencial por sesión (`SessionStore` + `FlowState`). El servidor rechaza con `BLOCKED` cualquier `operacion_id` o `serie_id` que no haya sido descubierto y registrado previamente en la sesión actual, indicando exactamente qué herramienta llamar primero (`required_step` y `next_step`).
3. **Trazabilidad obligatoria:** Todo resultado de datos incluye un objeto `source` estructurado con la operación/cuadro oficial (`id_grupo`, código, nombre, sector), metadatos de la serie (`serie_id`, `token`, `id_serie`, nombre, ruta jerárquica, unidad, frecuencia), rango de fechas aplicado y URL pública oficial en BCEData.
4. **Solo lectura y transporte `stdio`:** Ejecución limpia mediante `uv run bcedata-mcp` con transporte `stdio` por defecto (y soporte opcional para `streamable-http` vía variables de entorno), garantizando cero escritura en `stdout` fuera del protocolo JSON-RPC (todo log eventual va a `stderr`).
5. **Alcance puro de datos:** Exclusivamente descubrimiento, validación y extracción de cifras oficiales. No incluye cálculos ni transformaciones macroeconómicas.

---

## 2. Análisis de la API de BCEData y Diseño del Catálogo

La inspección en vivo de la API pública de BCEData (`https://contenido.bce.fin.ec/wp-json/bcedata/v1`) reveló los siguientes endpoints de solo lectura:

| Endpoint | Parámetros | Respuesta y Rol en `bcedata-mcp` |
|---|---|---|
| `GET /tree` | Ninguno | Devuelve la jerarquía completa (101 nodos: capítulos nivel 1, subcapítulos nivel 2 y **81 cuadros estadísticos** con `id_grupo` entero, código como `3.2.3` y nombre). Alimenta el catálogo de operaciones (`OperationsCatalog`). |
| `GET /bundle/{id_grupo}` | `id_grupo: int` | Devuelve el contexto del cuadro (`cod_grupo`, `nom_grupo`, `unidad_grupo`), `frecuencias` disponibles (`Semanal`, `Mensual`, `Trimestral`, `Anual`), `unidades` por frecuencia, `range_by_freq` (`minYm`, `maxYm` en formato `YYYY-MM`) y `rows` (filas con `tipo="Series"`, `token`, `label`, `ruta`, `nivel`, `orden`). |
| `GET /search-series` | `q: str`, `limit: int` | Busca series directamente en todo el catálogo de BCEData y devuelve `items` con `token`, `id_serie`, `nombre_serie`, `ruta`, `id_grupo`, `cod_grupo`, `nom_grupo`, `frecuencia` y `unidad`. |
| `GET /grid` | `id_grupo`, `frecuencia`, `unidad`, `desde`, `hasta` | Devuelve `columns` (ej. `["Ene 2026", "Feb 2026"]`, `["2026-II"]`, `[2025]`) y `rows` correspondientes exactamente a esa combinación `(id_grupo, frecuencia, unidad)`, con el diccionario `values: {periodo: valor}` para cada serie. |
| `GET /meta` | `token`, `frecuencia`, `unidad` | Devuelve la ficha técnica oficial de la serie: `nom_serie`, `definicion`, `ruta`, `unidad`, `frecuencia`, `ultimo_valor`, `fecha_ultimo_dato`, `cuadro`, `fuente`, `sector`, `aniobase`, `manual`, `revision`, `rezago`, `tipodato`, `fecha_actualiza` y `link` (URL al PDF metodológico). |

### 2.1. Identificador Canónico de Serie (`serie_id`)

En BCEData, un mismo `token` puede existir en varias frecuencias (ej. Cuadro 9 tiene las mismas 55 series en frecuencia `Mensual`, `Trimestral` y `Anual`), y dentro de un cuadro con múltiples unidades (ej. Cuadro 63 IPC tiene `Indice` y `Porcentaje`), cada serie pertenece a una combinación específica de `(id_grupo, frecuencia, unidad, token)`. Además, tanto `/meta` como `/grid` exigen conocer `frecuencia` y `unidad`.

Por tanto, `bcedata-mcp` define un **`serie_id` canónico, determinista y autodescriptivo**:
```text
{id_grupo}:{frecuencia}:{unidad}:{token}
```
*Ejemplo:* `71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl`

**Ventajas arquitectónicas de este `serie_id`:**
- Identifica sin ambigüedad la serie, su cuadro (`id_grupo`), su `frecuencia`, su `unidad` y su `token` criptográfico oficial.
- Permite que `obtener_metadatos_serie` consulte `/meta?token=...&frecuencia=...&unidad=...` directamente sin requerir parámetros extra.
- Permite que `obtener_datos_bce` agrupe múltiples `series_ids` que comparten `(id_grupo, frecuencia, unidad)` en **una sola petición HTTP a `/grid`**, extrayendo múltiples series de un mismo cuadro simultáneamente con mínima latencia.
- Al ser registrado en la whitelist de `FlowState` durante el Paso 2 (`listar_series_bce`), impide por completo que el LLM invente o altere el `id_grupo`, la frecuencia, la unidad o el token.

### 2.2. Resolución de Unidades por Serie en Cuadros Multi-Unidad

Cuando `listar_series_bce` consulta un cuadro vía `/bundle/{id_grupo}`:
- Si una frecuencia tiene **una sola unidad** (la mayoría de los cuadros), todas las filas `tipo == "Series"` del bundle se asignan directamente a esa `(frecuencia, unidad)` con su cobertura `range_by_freq[frecuencia]`.
- Si una frecuencia tiene **múltiples unidades** (ej. Cuadro 63 con `Indice` y `Porcentaje`, o Cuadro 71 con `Indice`, `Millones de USD` y `Porcentaje`), el cliente realiza en paralelo una consulta ultraligera a `/grid` para el último mes (`desde=maxYm`, `hasta=maxYm`) por cada unidad (y la cachea en `TTLCache`), mapeando exactamente qué `token` corresponde a qué `unidad`. Así nunca se registran combinaciones `(token, unidad)` inválidas.

---

## 3. Flujo Guiado y Control de Estado (`state.py`)

Siguiendo el patrón de `es-ine/mcp`, el estado se gestiona mediante:
1. **`OperationsCatalog` (Global compartido, cacheado con TTL de 6 horas):**
   - Construido a partir de `GET /tree`.
   - Enlaza cada cuadro (`id_grupo` no nulo, ej. `71`) con su código oficial extraído de `desc_clasificador` (ej. `"3.2.3"`), su nombre (`"Balanza Comercial"`), y su ruta temática jerárquica de nivel 1 y nivel 2 (ej. `sector: "3. ESTADÍSTICAS DEL SECTOR EXTERNO"`, `subtema: "3.2 Balanza Comercial"`).
   - Permite resolver una operación tanto por `id_grupo` (`"71"`) como por código oficial (`"3.2.3"`).
2. **`FlowState` (Por sesión de cliente en `SessionStore` con política LRU):**
   - `discovered_operations: set[str]`: IDs de operación (`id_grupo`) que han sido devueltos al cliente en el Paso 1 (`buscar_operaciones_bce`).
   - `registered_series: dict[str, dict]`: Mapa `serie_id -> metadata_basica` con todas las series devueltas al cliente en el Paso 2 (`listar_series_bce`).
   - `inspected_metadata: dict[str, dict]`: Mapa `serie_id -> ficha_tecnica` con las series validadas en el Paso 3 (`obtener_metadatos_serie`).
3. **Reglas de Bloqueo (`BLOCKED` Guardrails):**
   - **Llamar a `listar_series_bce(operacion_id=...)`:** Si `operacion_id` no fue devuelto previamente por `buscar_operaciones_bce` en la sesión actual, devuelve un error `BLOCKED` indicando que debe ejecutarse primero el Paso 1 (`buscar_operaciones_bce`). *(Nota: si se llama a `listar_series_bce` solo con `query` usando `/search-series`, también se exige haber ejecutado al menos una búsqueda en `buscar_operaciones_bce` o se registran automáticamente las operaciones asociadas; para mantener el rigor de `mcp-main`, exigiremos que el Paso 1 `buscar_operaciones_bce` haya sido invocado primero en la sesión).*
   - **Llamar a `obtener_metadatos_serie(series_ids=...)`:** Verifica que cada `serie_id` exista en `state.registered_series` (Paso 2 completado). Cualquier ID inventado o no listado previamente es rechazado con `BLOCKED` indicando llamar a `listar_series_bce` (Paso 2).
   - **Llamar a `obtener_datos_bce(series_ids=...)`:** Verifica que cada `serie_id` haya pasado por el Paso 2 (`registered_series`) y el Paso 3 (`inspected_metadata`). Si se omitió el Paso 2 o el Paso 3 para un `serie_id`, devuelve `BLOCKED` indicando el `required_step` (`2` o `3`) y el mensaje `next_step` correspondiente.

---

## 4. Contrato JSON de las 4 Herramientas MCP

Todas las herramientas están fuertemente tipadas con **Pydantic v2** (`extra="forbid"`, `str_strip_whitespace=True`) y anotadas con `readOnlyHint=True`, `destructiveHint=False`, `openWorldHint=True`.

### Herramienta 1: `buscar_operaciones_bce` (Paso 1)

- **Firma:** `buscar_operaciones_bce(query: str = "") -> str`
- **Modelo Pydantic de entrada (`BuscarOperacionesInput`):**
  ```json
  {
    "query": "balanza comercial exportaciones"
  }
  ```
  *(Si `query` está vacío o es `""`, devuelve el catálogo completo de los 81 cuadros estadísticos).*
- **Comportamiento:** Descarga `/tree` (con caché TTL), aplica el filtro literal tolerante a acentos, raíces y plurales (`utils.py` replicado de `mcp-main`) contra código, nombre, sector y subtema, registra los `operacion_id` devueltos en `state.discovered_operations` y retorna:
- **Contrato JSON de salida:**
  ```json
  {
    "usage_rules": "...",
    "total_operations_catalog": 81,
    "query": "balanza comercial",
    "matches": 4,
    "filter_mode": "all_words",
    "truncated": false,
    "operations": [
      {
        "operacion_id": "71",
        "codigo": "3.2.3",
        "nombre": "Balanza Comercial",
        "sector": "3. ESTADÍSTICAS DEL SECTOR EXTERNO",
        "subtema": "3.2 Balanza Comercial",
        "descripcion": "3.2.3 Balanza Comercial (3. ESTADÍSTICAS DEL SECTOR EXTERNO > 3.2 Balanza Comercial)"
      }
    ],
    "next_step": "Paso 2: Llama a listar_series_bce pasando un operacion_id válido devuelto en esta lista (y opcionalmente un filtro query) para descubrir las series y sus IDs exactos."
  }
  ```

### Herramienta 2: `listar_series_bce` (Paso 2)

- **Firma:** `listar_series_bce(operacion_id: str | None = None, query: str | None = None) -> str`
- **Modelo Pydantic de entrada (`ListarSeriesInput`):**
  ```json
  {
    "operacion_id": "71",
    "query": "exportaciones petroleras"
  }
  ```
  *(Al menos uno de `operacion_id` o `query` debe ser proporcionado).*
- **Comportamiento:**
  - Valida que el Paso 1 haya sido ejecutado (si se pasa `operacion_id`, verifica que pertenezca a `state.discovered_operations`; si no, devuelve `BLOCKED` apuntando al Paso 1).
  - Si se proporciona `operacion_id`: consulta `/bundle/{id_grupo}` (y resuelve el mapeo de unidades si el cuadro es multi-unidad), filtra con `query` (si se indicó) sobre nombre, ruta, unidad y frecuencia.
  - Si `operacion_id` es `None` y se proporciona `query`: consulta `/search-series?q={query}&limit=100` (complementado con búsqueda en operaciones ya descubiertas).
  - Registra todos los `serie_id` encontrados en `state.registered_series` de la sesión actual.
- **Contrato JSON de salida:**
  ```json
  {
    "operacion_id": "71",
    "operacion": {
      "operacion_id": "71",
      "codigo": "3.2.3",
      "nombre": "Balanza Comercial",
      "sector": "3. ESTADÍSTICAS DEL SECTOR EXTERNO"
    },
    "query": "exportaciones petroleras",
    "total_series_in_operation": 13,
    "matches": 2,
    "filter_mode": "all_words",
    "truncated": false,
    "series": [
      {
        "serie_id": "71:Mensual:Millones de USD:MzA3NzpmODFmZGE2YzQwYzAzMWE4",
        "id_serie": 3077,
        "token": "MzA3NzpmODFmZGE2YzQwYzAzMWE4",
        "nombre": "Total Exportaciones Petroleras",
        "ruta": "exportaciones FOB > total exportaciones petroleras",
        "operacion_id": "71",
        "codigo_cuadro": "3.2.3",
        "nombre_cuadro": "Balanza Comercial",
        "frecuencia": "Mensual",
        "unidad": "Millones de USD",
        "cobertura_temporal": {
          "desde": "1990-01",
          "hasta": "2026-09"
        }
      }
    ],
    "next_step": "Paso 3: Llama a obtener_metadatos_serie pasando la lista de series_ids seleccionados en una sola llamada por lote para validar su ficha técnica antes de descargar datos."
  }
  ```

### Herramienta 3: `obtener_metadatos_serie` (Paso 3)

- **Firma:** `obtener_metadatos_serie(series_ids: list[str]) -> str`
- **Modelo Pydantic de entrada (`ObtenerMetadatosInput`):**
  ```json
  {
    "series_ids": [
      "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
      "71:Mensual:Millones de USD:MzA3NzpmODFmZGE2YzQwYzAzMWE4"
    ]
  }
  ```
- **Comportamiento:**
  - Verifica para cada `serie_id` que haya sido registrado en `state.registered_series` en el Paso 2. Si alguno no existe en la sesión, devuelve `BLOCKED` para ese ítem indicando llamar a `listar_series_bce` (Paso 2).
  - Consulta en paralelo (`asyncio.gather` con semáforo de concurrencia) el endpoint `GET /meta?token=...&frecuencia=...&unidad=...` para todos los IDs válidos, combinándolo con la cobertura de fechas `desde`/`hasta` del bundle del cuadro.
  - Registra los metadatos validados en `state.inspected_metadata`.
- **Contrato JSON de salida:**
  ```json
  {
    "total_requested": 1,
    "results": [
      {
        "serie_id": "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
        "id_serie": 3076,
        "token": "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
        "nombre": "Total Exportaciones",
        "ruta": "exportaciones FOB > total exportaciones",
        "cuadro": {
          "operacion_id": "71",
          "codigo": "3.2.3",
          "nombre": "3.2.3 balanza comercial - cifras mensuales",
          "sector": "Externo"
        },
        "unidad": "Millones de USD",
        "periodicidad": "Mensual",
        "cobertura_temporal": {
          "fecha_inicio": "1990-01",
          "fecha_fin": "2026-09",
          "fecha_ultimo_dato": "2026-09-01",
          "ultimo_valor": 3649.268571848
        },
        "ficha_metodologica": {
          "definicion": "Es el valor total de exportaciones de bienes en términos FOB en el mes de referencia",
          "fuente": "Servicio Nacional de Aduana del Ecuador, Petroecuador, Operador Nacional de Electricidad CENACE...",
          "tipo_dato": "Flujo",
          "revision": "Provisional",
          "rezago_dias": "45",
          "anio_base": "",
          "manual": "Manual Estad Comercio Internacional de Mercancías - Conceptos y Definiciones",
          "fecha_actualizacion": "2026-03-02",
          "url_metodologia": "https://contenido.bce.fin.ec/documentos/PublicacionesNotas/Catalogo/IEMensual/metodologia/ese5taed.pdf",
          "url_bcedata": "https://contenido.bce.fin.ec/bcedata/?id_grupo=71"
        }
      }
    ],
    "next_step": "Paso 4: Llama a obtener_datos_bce con los series_ids validados y el rango opcional desde/hasta (formato 'YYYY-MM') para extraer las observaciones oficiales."
  }
  ```

### Herramienta 4: `obtener_datos_bce` (Paso 4)

- **Firma:** `obtener_datos_bce(series_ids: list[str], desde: str | None = None, hasta: str | None = None) -> str`
- **Modelo Pydantic de entrada (`ObtenerDatosInput`):**
  ```json
  {
    "series_ids": [
      "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"
    ],
    "desde": "2026-01",
    "hasta": "2026-09"
  }
  ```
  *(Admite fechas en formato `YYYY-MM` o `YYYY`, normalizando `YYYY` a `YYYY-01` para `desde` y `YYYY-12` para `hasta`. Si se omiten `desde` y `hasta`, descarga los últimos 12 meses/periodos disponibles según `maxYm` del cuadro para evitar respuestas masivas innecesarias, indicando claramente el filtro aplicado).*
- **Comportamiento:**
  - Verifica para cada `serie_id` que haya completado el Paso 2 (`registered_series`) y el Paso 3 (`inspected_metadata`). Si falta alguno, devuelve `BLOCKED` con el paso requerido.
  - Agrupa los `series_ids` validados por `(id_grupo, frecuencia, unidad)` para realizar **una única llamada a `GET /grid`** por cada grupo en paralelo.
  - Extrae y limpia las observaciones (`periodo`, `fecha_iso`, `valor` numérico), preservando el orden cronológico y adjuntando el bloque obligatorio `source` con trazabilidad completa.
- **Contrato JSON de salida:**
  ```json
  {
    "total_requested": 1,
    "response_reminder": "OBLIGATORIO: Incluye SIEMPRE la fuente oficial de cada dato en tu respuesta final: nombre exacto de la serie, ID oficial, cuadro/operación, unidad de medida, frecuencia, periodo y URL pública de BCEData.",
    "results": [
      {
        "serie_id": "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
        "source": {
          "institucion": "Banco Central del Ecuador (BCE) - BCEData",
          "operacion": {
            "id": "71",
            "codigo": "3.2.3",
            "nombre": "Balanza Comercial",
            "sector": "3. ESTADÍSTICAS DEL SECTOR EXTERNO"
          },
          "serie": {
            "serie_id": "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
            "id_serie": 3076,
            "token": "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
            "nombre": "Total Exportaciones",
            "ruta": "exportaciones FOB > total exportaciones",
            "unidad": "Millones de USD",
            "frecuencia": "Mensual",
            "fuente_primaria": "Servicio Nacional de Aduana del Ecuador, Petroecuador..."
          },
          "applied_filters": {
            "desde": "2026-01",
            "hasta": "2026-09",
            "frecuencia": "Mensual",
            "unidad": "Millones de USD"
          },
          "url_referencia": "https://contenido.bce.fin.ec/bcedata/?id_grupo=71",
          "url_metodologia": "https://contenido.bce.fin.ec/documentos/PublicacionesNotas/Catalogo/IEMensual/metodologia/ese5taed.pdf"
        },
        "total_observations": 9,
        "observations": [
          {"periodo": "Ene 2026", "fecha": "2026-01", "valor": 3100.874412037},
          {"periodo": "Feb 2026", "fecha": "2026-02", "valor": 2760.008513911}
        ]
      }
    ]
  }
  ```

---

## 5. Árbol de Archivos Propuesto para `bcedata-mcp`

```text
C:\Users\jvcobos\Desktop\BCE\Proyectos\bce-mcp\bcedata-mcp\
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
│       ├── cache.py          # TTLCache en memoria con reloj inyectable para tests
│       ├── client.py         # Cliente HTTP asíncrono (httpx), semáforo, reintentos backoff y caché
│       ├── config.py         # Constantes, URLs de BCEData, TTLs y carga de instrucciones
│       ├── models.py         # Modelos Pydantic v2 para las 4 herramientas
│       ├── server.py         # Instancia MCP, registro de las 4 herramientas, recursos y punto de entrada main()
│       ├── state.py          # OperationsCatalog, FlowState, SessionStore y validaciones BLOCKED
│       └── utils.py          # Filtrado literal tolerante a acentos/plurales y parseo de periodos BCEData
└── tests/
    ├── conftest.py
    ├── test_cache.py
    ├── test_client.py
    ├── test_models.py
    ├── test_state.py         # Pruebas de guardrails y rechazo de IDs inventados o pasos saltados
    ├── test_tools_flow.py    # Pruebas integrales del flujo de 4 pasos y trazabilidad de fuente
    └── test_utils.py
```

### Compatibilidad del SDK `mcp` en `pyproject.toml`
Para evitar cualquier ruptura entre `mcp` v1 (`FastMCP`) y `mcp` v2 (`MCPServer`), fijaremos explícitamente la dependencia compatible y probada en el entorno local (`mcp[cli]>=1.2.0,<3.0.0` o la versión exacta de `mcp-main` con shim de importación seguro `MCPServer` / `FastMCP`) y verificaremos el arranque limpio en Windows con `uv run bcedata-mcp`.

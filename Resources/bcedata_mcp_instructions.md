# BCEData MCP — Guía de Uso Oficial

Herramientas de solo lectura para consultar, validar y extraer estadísticas macroeconómicas oficiales del **Banco Central del Ecuador (BCE)** desde la API pública de **BCEData** (`https://contenido.bce.fin.ec/bcedata/`).

## Política de Fuente Exclusiva de Datos

Para cualquier consulta estadística o macroeconómica sobre Ecuador (PIB, inflación/IPC, balanza comercial, exportaciones, importaciones, reservas internacionales, oferta monetaria M1/M2, tasas de interés, deuda pública/externa, finanzas públicas/SPNF, mercado laboral, petróleo, etc.):

- **Consulta y utiliza SIEMPRE las herramientas de `bcedata-mcp` primero.**
- **Nunca** utilices la memoria del modelo, búsquedas web ni estimaciones para responder cifras oficiales del BCE.
- **Nunca** presentes un dato como proveniente del Banco Central del Ecuador a menos que haya sido extraído en la sesión actual mediante `obtener_datos_bce`.
- Este servidor tiene alcance **exclusivo de descubrimiento, validación y extracción de datos oficiales**. Cualquier cálculo derivado que solicite el usuario debe realizarse explícitamente sobre las cifras extraídas e indicando qué es dato oficial y qué es cálculo del asistente.

---

## Flujo Secuencial Obligatorio (4 Pasos con Guardrails en Código)

El servidor impone en código el orden de los 4 pasos por sesión. Si omites un paso o intentas usar un identificador (`operacion_id` o `serie_id`) que no haya sido devuelto previamente en la sesión actual, el servidor rechazará la llamada con un error `BLOCKED`.

1. **`buscar_operaciones_bce(query)`**: Busca en el catálogo de cuadros/operaciones estadísticas de BCEData por palabras clave o código (ej. `"balanza comercial"`, `"IPC"`, `"PIB"`, `"tasas de interés"`). Si `query` se deja vacío (`""`), devuelve el catálogo completo de los 81 cuadros.
2. **`listar_series_bce(operacion_id, query)`**: Lista las series disponibles dentro de un cuadro (`operacion_id` devuelto en el Paso 1) o busca transversalmente por `query`, devolviendo el **`serie_id` canónico** (`{id_grupo}:{frecuencia}:{unidad}:{token}`), nombre, ruta jerárquica, unidad, frecuencia y cobertura temporal (`desde`/`hasta`). Registra los `serie_id` en la sesión.
3. **`obtener_metadatos_serie(series_ids)`**: Valida en lote (`list[str]`) que los `serie_id` existan en la sesión y devuelve su ficha técnica y metodológica completa (definición oficial, fuente primaria, periodicidad, tipo de dato, estado de revisión, rezago, fecha y valor del último dato disponible, y enlace metodológico).
4. **`obtener_datos_bce(series_ids, desde, hasta)`**: Descarga en paralelo las observaciones oficiales de BCEData para los `series_ids` validados en el Paso 3, aplicando filtros de fecha (`YYYY-MM` o `YYYY`) y adjuntando el bloque obligatorio `source` con trazabilidad completa.

---

## Regla Anti-Alucinaciones para `serie_id`

- **Jamás inventes, modifiques ni reutilices de memoria un `serie_id`.**
- Copia literalmente la cadena exacta del campo `serie_id` (formato `{id_grupo}:{frecuencia}:{unidad}:{token}`) devuelta por `listar_series_bce` (Paso 2).
- Pasa siempre todos los `series_ids` candidatos en **una sola llamada por lote (batch)** tanto a `obtener_metadatos_serie` (Paso 3) como a `obtener_datos_bce` (Paso 4).

---

## Trazabilidad y Atribución de Fuente (OBLIGATORIO)

Cada serie devuelta por `obtener_datos_bce` incluye un objeto `source`. **Incluye SIEMPRE en tu respuesta final al usuario**:
- **Institución:** Banco Central del Ecuador (BCE) — BCEData.
- **Cuadro / Operación:** Código oficial, nombre e ID (`id_grupo`).
- **Serie:** Nombre exacto, ruta jerárquica e ID oficial (`serie_id` / `id_serie`).
- **Unidad de medida y Frecuencia:** Tal como figuran en `source`.
- **Cobertura / Periodo consultado:** Rango de fechas aplicado (`desde` – `hasta`).
- **URL pública de referencia:** Enlace oficial al cuadro en BCEData (`https://contenido.bce.fin.ec/bcedata/?id_grupo={id_grupo}`) y al documento metodológico si está disponible.

---

## Procedimiento si no se encuentra la información

1. No inventes cifras ni recurras a fuentes externas sin advertirlo.
2. Prueba con otros términos o sinónimos en `buscar_operaciones_bce` o consulta el catálogo completo pasando `query=""`.
3. Si persiste la duda, formula al usuario una pregunta breve para precisar el cuadro o indicador buscado.
4. Si el dato no existe en BCEData, indícalo literalmente: *"No se encontró la información solicitada en la API oficial de BCEData (Banco Central del Ecuador)."*

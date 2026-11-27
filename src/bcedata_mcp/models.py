# -*- coding: utf-8 -*-
"""Modelos de entrada (Pydantic v2) para las 4 herramientas de `bcedata-mcp`.

Define restricciones estrictas (longitudes máximas, listas no vacías, `extra="forbid"`)
para validar los parámetros antes de realizar llamadas HTTP o consultar el estado.
"""

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class BuscarOperacionesInput(BaseModel):
    """Parámetros de entrada para `buscar_operaciones_bce` (Paso 1)."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        extra="forbid",
    )

    query: str = Field(
        default="",
        description=(
            "Términos de búsqueda para localizar cuadros/operaciones estadísticas en BCEData "
            "por nombre, código oficial (ej. '3.2.3', '4.2.1'), siglas (IPC, PIB, M1, M2, SPNF, FOB, CIF) "
            "o sector temático (monetario, fiscal, externo, real, precios, empleo, petróleo, tasas). "
            "Si se envía vacío (''), devuelve el catálogo completo de los 81 cuadros estadísticos."
        ),
        max_length=200,
    )


class ListarSeriesInput(BaseModel):
    """Parámetros de entrada para `listar_series_bce` (Paso 2)."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        extra="forbid",
    )

    operacion_id: Optional[str] = Field(
        default=None,
        description=(
            "ID oficial (`operacion_id`, ej. '71' o '63') o código oficial (ej. '3.2.3' o '4.2.1') "
            "del cuadro estadístico obtenido en el Paso 1 (`buscar_operaciones_bce`)."
        ),
        max_length=50,
    )
    query: Optional[str] = Field(
        default=None,
        description=(
            "Filtro de texto opcional para buscar series por nombre, ruta jerárquica, unidad o frecuencia "
            "(ej. 'exportaciones petroleras', 'variación anual', 'millones de usd'). "
            "Si `operacion_id` se omite, `query` es obligatorio y realiza una búsqueda transversal en BCEData."
        ),
        max_length=200,
    )


class ObtenerMetadatosInput(BaseModel):
    """Parámetros de entrada para `obtener_metadatos_serie` (Paso 3)."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        extra="forbid",
    )

    series_ids: list[str] = Field(
        ...,
        description=(
            "Lista de identificadores canónicos de serie (`serie_id` en formato "
            "'{id_grupo}:{frecuencia}:{unidad}:{token}') devueltos por `listar_series_bce` (Paso 2). "
            "Agrupa todos los `series_ids` que quieras consultar en una sola llamada por lote (máx. 25)."
        ),
        min_length=1,
        max_length=25,
    )


class ObtenerDatosInput(BaseModel):
    """Parámetros de entrada para `obtener_datos_bce` (Paso 4)."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        extra="forbid",
    )

    series_ids: list[str] = Field(
        ...,
        description=(
            "Lista de identificadores canónicos de serie (`serie_id` en formato "
            "'{id_grupo}:{frecuencia}:{unidad}:{token}') previamente validados con "
            "`obtener_metadatos_serie` (Paso 3). Agrupa todas las series en una sola llamada (máx. 25)."
        ),
        min_length=1,
        max_length=25,
    )
    desde: Optional[str] = Field(
        default=None,
        description=(
            "Fecha inicial opcional en formato 'YYYY-MM' (ej. '2024-01') o año 'YYYY' (ej. '2024'). "
            "Si se omiten `desde` y `hasta`, se descargan por defecto los últimos 12 meses disponibles."
        ),
        max_length=20,
    )
    hasta: Optional[str] = Field(
        default=None,
        description=(
            "Fecha final opcional en formato 'YYYY-MM' (ej. '2026-09') o año 'YYYY' (ej. '2026'). "
            "Si se omite, se usa la fecha más reciente disponible (`maxYm`) del cuadro."
        ),
        max_length=20,
    )

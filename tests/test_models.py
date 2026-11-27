# -*- coding: utf-8 -*-
"""Pruebas unitarias para `bcedata_mcp.models` (validación Pydantic v2)."""

import pytest
from pydantic import ValidationError

from bcedata_mcp.models import (
    BuscarOperacionesInput,
    ListarSeriesInput,
    ObtenerDatosInput,
    ObtenerMetadatosInput,
)


def test_buscar_operaciones_input_strips_whitespace_and_forbids_extra():
    m = BuscarOperacionesInput(query="  balanza comercial  ")
    assert m.query == "balanza comercial"
    with pytest.raises(ValidationError):
        BuscarOperacionesInput(query="ipc", extra_field="no")  # type: ignore[call-arg]


def test_listar_series_input_accepts_optional_fields():
    m = ListarSeriesInput(operacion_id=" 71 ", query=" exportaciones ")
    assert m.operacion_id == "71"
    assert m.query == "exportaciones"


def test_obtener_metadatos_and_datos_require_non_empty_list():
    with pytest.raises(ValidationError):
        ObtenerMetadatosInput(series_ids=[])
    with pytest.raises(ValidationError):
        ObtenerDatosInput(series_ids=[])

    m = ObtenerDatosInput(
        series_ids=["71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"],
        desde="2026-01",
        hasta="2026-09",
    )
    assert len(m.series_ids) == 1

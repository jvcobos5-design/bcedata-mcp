# -*- coding: utf-8 -*-
"""Pruebas unitarias para `bcedata_mcp.utils`."""

import pytest

from bcedata_mcp.utils import (
    build_serie_id,
    decode_id_serie_from_token,
    filter_items,
    normalize_ruta,
    normalize_ym_bound,
    parse_bcedata_period_to_ym,
    parse_serie_id,
    shift_ym_back,
)


def test_build_and_parse_serie_id():
    sid = build_serie_id(71, "Mensual", "Millones de USD", "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl")
    assert sid == "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"
    parsed = parse_serie_id(sid)
    assert parsed == {
        "operacion_id": "71",
        "frecuencia": "Mensual",
        "unidad": "Millones de USD",
        "token": "MzA3Njo4ZjA3NDlkNGMxMWUxMjJl",
    }
    assert parse_serie_id("invalid_id") is None
    assert parse_serie_id("abc:Mensual:USD:tok") is None


def test_decode_id_serie_from_token():
    assert decode_id_serie_from_token("MzA3Njo4ZjA3NDlkNGMxMWUxMjJl") == 3076
    assert decode_id_serie_from_token("NzgwOjI3M2U2NTc1ZWZmZjM0YzA") == 780
    assert decode_id_serie_from_token("not-base64-token!!!") is None


def test_normalize_ruta():
    assert normalize_ruta("exportaciones FOB\\total exportaciones") == "exportaciones FOB > total exportaciones"
    assert normalize_ruta("A > B \\ C") == "A > B > C"
    assert normalize_ruta(None) == ""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ene 2026", "2026-01"),
        ("Sep 2026", "2026-09"),
        ("Dic 2025", "2025-12"),
        ("2026-II", "2026-06"),
        ("2025-IV", "2025-12"),
        (2025, "2025-12"),
        ("2024", "2024-12"),
        ("Oct 2026 (05 al 11)", "2026-10"),
    ],
)
def test_parse_bcedata_period_to_ym(raw, expected):
    assert parse_bcedata_period_to_ym(raw) == expected


def test_normalize_ym_bound_and_shift():
    assert normalize_ym_bound("2025", is_end=False) == "2025-01"
    assert normalize_ym_bound("2025", is_end=True) == "2025-12"
    assert normalize_ym_bound("2026-09-01") == "2026-09"
    assert shift_ym_back("2026-09", 11) == "2025-10"
    with pytest.raises(ValueError):
        normalize_ym_bound("09/2026")


def test_filter_items_tolerant_to_accents_and_plurals():
    catalog = [
        {"operacion_id": "71", "codigo": "3.2.3", "nombre": "Balanza Comercial", "descripcion": "Exportaciones e importaciones"},
        {"operacion_id": "63", "codigo": "4.2.1", "nombre": "Índice de Precios al Consumidor", "descripcion": "Inflación mensual"},
    ]
    res1 = filter_items(catalog, "exportacion")
    assert res1["filter_mode"] == "all_words"
    assert [i["operacion_id"] for i in res1["items"]] == ["71"]

    res2 = filter_items(catalog, "indice precios")
    assert [i["operacion_id"] for i in res2["items"]] == ["63"]

    res3 = filter_items(catalog, "3.2.3")
    assert [i["operacion_id"] for i in res3["items"]] == ["71"]

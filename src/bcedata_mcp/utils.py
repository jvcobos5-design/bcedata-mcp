# -*- coding: utf-8 -*-
"""Utilidades ligeras para filtrado literal tolerante, normalización de rutas,
decodificación de tokens y parseo de periodos de BCEData.

Replicando el principio de 'es-ine/mcp', no utiliza embeddings ni funciones de
scoring opacas: aplica un filtro literal tolerante a tildes, plurales y variantes
de raíz para que el LLM elija leyendo los nombres y descripciones oficiales.
"""

import base64
import html
import re
import unicodedata
from typing import Any, Optional

# Palabras vacías (stop words) que no aportan valor semántico al filtrar.
_STOP = {
    "los", "las", "del", "por", "con", "una", "uno", "para", "que", "sus",
    "segun", "entre", "sobre", "como", "este", "esta", "cual", "cuales",
    "the", "and", "for", "with", "from", "that", "this",
}

_MONTHS_ES = {
    "ene": "01",
    "feb": "02",
    "mar": "03",
    "abr": "04",
    "may": "05",
    "jun": "06",
    "jul": "07",
    "ago": "08",
    "sep": "09",
    "sept": "09",
    "oct": "10",
    "nov": "11",
    "dic": "12",
}

_QUARTERS_ROMAN = {
    "I": "03",
    "II": "06",
    "III": "09",
    "IV": "12",
    "1": "03",
    "2": "06",
    "3": "09",
    "4": "12",
}


def _normalize(text: str) -> str:
    """Convierte a minúsculas y elimina tildes/diacríticos."""
    if not text:
        return ""
    return unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode()


def _words(text: str) -> list[str]:
    """Extrae palabras normalizadas (letras, dígitos y códigos con puntos como '3.2.3')."""
    norm = _normalize(text)
    tokens = re.findall(r"[a-z0-9]+(?:\.[a-z0-9]+)*", norm)
    expanded: list[str] = []
    for t in tokens:
        expanded.append(t)
        if "." in t:
            expanded.extend(p for p in t.split(".") if p)
    return expanded


def _root(w: str) -> str:
    """Raíz aproximada para emparejar variantes sin stemmer pesado.

    Ejemplos: exportaciones / exportacion -> 'expor'; precios -> 'preci'.
    Siglas cortas (IPC, PIB, FOB, CIF, M1, M2, SPNF) y códigos ('3.2.3') se comparan completos.
    """
    if "." in w or any(ch.isdigit() for ch in w):
        return w
    if len(w) >= 6:
        return w[:5]
    if len(w) > 3 and w.endswith("s"):
        return w[:-1]
    return w


def _roots(phrase: str) -> list[tuple[str, str]]:
    """Pares (palabra, raíz) de una frase de búsqueda, excluyendo stop words."""
    return [
        (w, _root(w))
        for w in _words(phrase)
        if (len(w) >= 2 or w.isdigit()) and w not in _STOP
    ]


def _item_words(item: dict[str, Any]) -> list[str]:
    """Palabras clave del ítem (nombre, código, ruta, unidad, frecuencia, sector, subtema, IDs)."""
    keys = (
        "nombre", "codigo", "operacion_id", "serie_id", "id_serie",
        "ruta", "unidad", "frecuencia", "sector", "subtema",
        "Nombre", "Codigo", "Id", "nombre_cuadro", "codigo_cuadro",
    )
    parts = [str(item.get(k) or "") for k in keys]
    for v in item.values():
        if isinstance(v, dict) and (v.get("nombre") or v.get("Nombre")):
            parts.append(str(v.get("nombre") or v.get("Nombre")))
    return _words(" ".join(parts))


def _desc_words(item: dict[str, Any]) -> list[str]:
    """Palabras únicas de la descripción del ítem."""
    raw = str(item.get("descripcion") or item.get("Descripcion") or "")
    desc = html.unescape(raw)
    return sorted(set(_words(desc)))


def _matches(words: list[str], root: str) -> bool:
    """True si alguna palabra del ítem comienza con la raíz indicada."""
    return any(w.startswith(root) for w in words)


def compact(item: dict[str, Any]) -> dict[str, Any]:
    """Elimina campos vacíos preservando la estructura limpia del diccionario."""
    out: dict[str, Any] = {}
    for k, v in item.items():
        if v in (None, "", [], {}):
            continue
        out[k] = v
    return out


def filter_items(
    items: list[dict[str, Any]],
    query: str | None = None,
    limit: int = 100,
    use_description: bool = True,
) -> dict[str, Any]:
    """Filtro literal tolerante para UNA consulta (sin alterar el orden del catálogo salvo por relevancia directa).

    1. Sin query -> devuelve todo el catálogo (hasta `limit`).
    2. Con query -> ítems que contienen TODAS las palabras (o variantes de su raíz).
    3. Si ninguno coincide con todas -> ítems que contienen CUALQUIER palabra, ordenados por número de palabras coincidentes.
    4. Si aun así ninguno coincide -> devuelve todos los ítems (`no_matches_returning_all`) para que el LLM decida.
    """
    total = len(items)
    selected, mode = items, "no_filter"
    roots = [r for _, r in _roots(query)] if query and query.strip() else []

    if roots:
        texts = [
            (
                it,
                _item_words(it) + (_desc_words(it) if use_description else []),
            )
            for it in items
        ]
        all_match = [it for it, ws in texts if all(_matches(ws, r) for r in roots)]
        if all_match:
            selected, mode = all_match, "all_words"
        else:
            scored_any = []
            for it, ws in texts:
                hit_count = sum(1 for r in roots if _matches(ws, r))
                if hit_count > 0:
                    scored_any.append((hit_count, it))
            if scored_any:
                scored_any.sort(key=lambda x: -x[0])
                selected = [it for _, it in scored_any]
                mode = "any_word"
            else:
                mode = "no_matches_returning_all"

    return {
        "total_catalog": total,
        "matches": len(selected),
        "filter_mode": mode,
        "truncated": len(selected) > limit,
        "items": [compact(i) for i in selected[:limit]],
    }


def search_multiple(
    items: list[dict[str, Any]],
    phrases: list[str],
    limit: int = 100,
    use_description: bool = True,
) -> dict[str, Any]:
    """Búsqueda por unión de frases/términos múltiples (compatible con el patrón de es-ine/mcp)."""
    clean_phrases = [p.strip() for p in phrases if p and p.strip()]
    if not clean_phrases:
        return filter_items(items, None, limit=limit, use_description=use_description)
    if len(clean_phrases) == 1:
        return filter_items(items, clean_phrases[0], limit=limit, use_description=use_description)

    total = len(items)
    parsed = [(f, _roots(f)) for f in clean_phrases]
    parsed = [(f, rs) for f, rs in parsed if rs]
    name_ws = [_item_words(it) for it in items]
    desc_ws = [_desc_words(it) if use_description else [] for it in items]

    found: list[tuple[dict[str, Any], list[str], list[str]]] = []
    for it, nw, dw in zip(items, name_ws, desc_ws):
        hits_name: list[str] = []
        hits_desc: list[str] = []
        for f, rs in parsed:
            if all(_matches(nw, r) for _, r in rs):
                hits_name.append(f)
            elif dw and all(_matches(nw, r) or _matches(dw, r) for _, r in rs):
                hits_desc.append(f)
        if hits_name or hits_desc:
            found.append((it, hits_name, hits_desc))
    mode = "union_of_phrases" + ("+description" if use_description else "")

    if not found:
        mode = "any_word" + ("+description" if use_description else "")
        for it, nw, dw in zip(items, name_ws, desc_ws):
            hits_name = sorted({p for _, rs in parsed for p, r in rs if _matches(nw, r)})
            hits_desc = sorted(
                {p for _, rs in parsed for p, r in rs if dw and _matches(dw, r)}
                - set(hits_name)
            )
            if hits_name or hits_desc:
                found.append((it, hits_name, hits_desc))

    if not found:
        return {
            "total_catalog": total,
            "matches": total,
            "filter_mode": "no_matches_returning_all",
            "truncated": total > limit,
            "items": [compact(i) for i in items[:limit]],
        }

    found.sort(key=lambda x: -(len(x[1]) + len(x[2])))
    out = []
    for it, hits_name, hits_desc in found[:limit]:
        entry = {**compact(it), "matched_terms": hits_name + hits_desc}
        out.append(entry)

    return {
        "total_catalog": total,
        "matches": len(found),
        "filter_mode": mode,
        "truncated": len(found) > limit,
        "items": out,
    }


def normalize_ruta(ruta: Optional[str]) -> str:
    """Normaliza las rutas jerárquicas de BCEData ('a\\b\\c') a formato legible ('a > b > c')."""
    if not ruta:
        return ""
    parts = [p.strip() for p in re.split(r"[\\>]+", str(ruta)) if p.strip()]
    return " > ".join(parts)


def decode_id_serie_from_token(token: str) -> Optional[int]:
    """Extrae el id_serie numérico desde el token base64 de BCEData ('{id_serie}:{hmac}')."""
    if not token:
        return None
    try:
        padded = token.strip() + "=" * (-len(token.strip()) % 4)
        decoded = base64.b64decode(padded).decode("utf-8", errors="ignore")
        prefix, _, _ = decoded.partition(":")
        return int(prefix) if prefix.isdigit() else None
    except Exception:
        return None


def build_serie_id(operacion_id: str | int, frecuencia: str, unidad: str, token: str) -> str:
    """Construye el identificador canónico de serie para bcedata-mcp."""
    return f"{str(operacion_id).strip()}:{frecuencia.strip()}:{unidad.strip()}:{token.strip()}"


def parse_serie_id(serie_id: str) -> Optional[dict[str, str]]:
    """Descompone y valida un `serie_id` canónico '{id_grupo}:{frecuencia}:{unidad}:{token}'."""
    if not serie_id or not isinstance(serie_id, str):
        return None
    parts = serie_id.strip().split(":", 3)
    if len(parts) != 4:
        return None
    op_id, freq, unit, token = (p.strip() for p in parts)
    if not op_id.isdigit() or not freq or not unit or not token:
        return None
    return {
        "operacion_id": op_id,
        "frecuencia": freq,
        "unidad": unit,
        "token": token,
    }


def parse_bcedata_period_to_ym(col: Any) -> str:
    """Convierte una etiqueta de columna de `/grid` de BCEData a formato ISO 'YYYY-MM' (o 'YYYY-MM-Wxx').

    Formatos de columna devueltos por BCEData:
    - Mensual: 'Ene 2026', 'Sept 2025' -> '2026-01', '2025-09'
    - Trimestral: '2026-II', '2025-IV' -> '2026-06', '2025-12'
    - Anual: 2025, '2025' -> '2025-12'
    - Semanal: 'Oct 2026 (05 al 11)' -> '2026-10'
    """
    s = str(col).strip()
    if re.fullmatch(r"\d{4}", s):
        return f"{s}-12"
    if re.fullmatch(r"\d{4}-\d{2}", s):
        return s

    # Trimestral: '2026-II' o '2026-T2'
    m_q = re.match(r"^(\d{4})\s*[-/]\s*(?:T|Q)?(I{1,3}|IV|[1-4])$", s, re.IGNORECASE)
    if m_q:
        year, q = m_q.group(1), m_q.group(2).upper()
        return f"{year}-{_QUARTERS_ROMAN.get(q, '12')}"

    # Mensual o Semanal: 'Ene 2026' o 'Oct 2026 (05 al 11)'
    m_m = re.match(r"^([A-Za-zÁÉÍÓÚáéíóú]{3,4})\.?\s+(\d{4})", s)
    if m_m:
        mon_raw = _normalize(m_m.group(1))
        year = m_m.group(2)
        mon = _MONTHS_ES.get(mon_raw) or _MONTHS_ES.get(mon_raw[:3])
        if mon:
            return f"{year}-{mon}"

    return s


def normalize_ym_bound(value: Optional[str], is_end: bool = False) -> Optional[str]:
    """Normaliza un límite de fecha ('YYYY' o 'YYYY-MM' o 'YYYY-MM-DD') a 'YYYY-MM'.

    Lanza ValueError si el formato no es válido.
    """
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    if re.fullmatch(r"\d{4}", s):
        return f"{s}-12" if is_end else f"{s}-01"
    m = re.match(r"^(\d{4})-(\d{2})(?:-\d{2})?$", s)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        if 1900 <= year <= 2100 and 1 <= month <= 12:
            return f"{year:04d}-{month:02d}"
    raise ValueError(
        f"Fecha inválida '{value}'. Usa el formato 'YYYY-MM' (ej. '2025-01') o 'YYYY' (ej. '2025')."
    )


def shift_ym_back(ym: str, months_back: int = 11) -> str:
    """Resta `months_back` meses a una fecha 'YYYY-MM' (útil para ventana por defecto de 12 meses)."""
    m = re.match(r"^(\d{4})-(\d{2})$", ym.strip())
    if not m:
        return ym
    year, month = int(m.group(1)), int(m.group(2))
    total = year * 12 + (month - 1) - max(0, months_back)
    new_year = total // 12
    new_month = (total % 12) + 1
    return f"{new_year:04d}-{new_month:02d}"

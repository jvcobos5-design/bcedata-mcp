# -*- coding: utf-8 -*-
"""Generador automático del catálogo oficial de cuadros y series disponibles en BCEData.

Reutiliza `bcedata_mcp.client.BCEDataClient` y `bcedata_mcp.state.OperationsCatalog`
para consultar en vivo `GET /tree` y `GET /bundle/{id_grupo}` (con resolución de unidades
y concurrencia controlada mediante `asyncio.Semaphore(5)`), generando `CATALOGO.md`
en la raíz del repositorio.
"""

from __future__ import annotations

import asyncio
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bcedata_mcp.client import BCEDataClient
from bcedata_mcp.state import OperationsCatalog


def _md_escape(text: Any) -> str:
    """Escapa caracteres que pueden romper celdas de tablas Markdown."""
    if text is None:
        return ""
    s = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
    return s.replace("|", "\\|")


async def generate_catalog() -> tuple[int, int, Path]:
    client = BCEDataClient(max_concurrency=5)
    sem = asyncio.Semaphore(5)
    catalog = OperationsCatalog()

    try:
        tree_nodes = await client.get_tree(ttl=0)
        operations = catalog.register_tree(tree_nodes)

        async def _fetch_op_series(op: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            async with sem:
                series = await client.expand_operation_series(
                    op["operacion_id"],
                    operation_info=op,
                    ttl=0,
                )
                return op, series

        tasks = [_fetch_op_series(op) for op in operations]
        results = await asyncio.gather(*tasks)

        # Filtrar exclusivamente cuadros con series reales disponibles en la API de BCEData
        available_ops: list[tuple[dict[str, Any], list[dict[str, Any]]]] = [
            (op, series) for op, series in results if series
        ]

        total_cuadros = len(available_ops)
        total_series = sum(len(series) for _, series in available_ops)
        fecha_gen = datetime.now().strftime("%Y-%m-%d")

        lines: list[str] = [
            "# Catálogo Oficial de Cuadros y Series Disponibles en BCEData",
            "",
            f"> **Fecha de generación automática:** `{fecha_gen}`  ",
            f"> **Fuente en vivo:** API REST oficial de [BCEData — Banco Central del Ecuador](https://contenido.bce.fin.ec/bcedata/) (`https://contenido.bce.fin.ec/wp-json/bcedata/v1`)  ",
            f"> **Cobertura disponible verificada:** **{total_cuadros}** cuadros estadísticos y **{total_series:,}** series oficiales.".replace(",", "."),
            "",
            "---",
            "",
            "## Cómo leer las tablas",
            "",
            "- **ID**: identificador interno del cuadro en la API de BCEData (`operacion_id`, p. ej. `71`).",
            "- **Código**: numeración jerárquica oficial del cuadro en BCEData (p. ej. `3.2.3`).",
            "- **Sector / Subtema**: rama económica dentro del árbol oficial del BCE.",
            "- **Nombre**: título oficial del cuadro tal como lo publica el Banco Central del Ecuador.",
            "",
            "---",
            "",
            "## 1. Índice general de cuadros",
            "",
            "| ID | Código | Sector | Subtema | Nombre | N.º Series |",
            "| :---: | :---: | --- | --- | --- | :---: |",
        ]

        for op, series in available_ops:
            oid = _md_escape(op.get("operacion_id"))
            codigo = _md_escape(op.get("codigo"))
            sector = _md_escape(op.get("sector"))
            subtema = _md_escape(op.get("subtema"))
            nombre = _md_escape(op.get("nombre"))
            n_series = len(series)
            lines.append(
                f"| `{oid}` | `{codigo}` | {sector} | {subtema} | {nombre} | {n_series} |"
            )

        lines.extend([
            "",
            "---",
            "",
            "## 2. Detalle de series por cuadro",
            "",
            "Cada bloque desplegable agrupa las series publicadas en vivo por cuadro estadístico dentro de su sector económico correspondiente.",
            "",
        ])

        # Agrupar por Sector manteniendo el orden oficial del árbol del BCE
        by_sector: "OrderedDict[str, list[tuple[dict[str, Any], list[dict[str, Any]]]]]" = OrderedDict()
        for op, series in available_ops:
            sec = op.get("sector") or "Otros"
            by_sector.setdefault(sec, []).append((op, series))

        for sector, group_items in by_sector.items():
            lines.append(f"### {_md_escape(sector)}")
            lines.append("")
            for op, series in group_items:
                oid = _md_escape(op.get("operacion_id"))
                codigo = _md_escape(op.get("codigo"))
                nombre = _md_escape(op.get("nombre"))
                subtema = _md_escape(op.get("subtema"))
                n_series = len(series)

                lines.append("<details>")
                lines.append(
                    f"<summary><strong>{codigo} — {nombre}</strong> (ID: <code>{oid}</code> · {n_series} series)</summary>"
                )
                lines.append("")
                lines.append(f"- **Subtema:** {subtema}")
                lines.append(
                    f"- **Enlace directo en BCEData:** [https://contenido.bce.fin.ec/bcedata/?id_grupo={oid}](https://contenido.bce.fin.ec/bcedata/?id_grupo={oid})"
                )
                lines.append("")
                lines.append("| ID Serie (`serie_id`) | Nombre de la Serie | Unidad de Medida | Frecuencia |")
                lines.append("| --- | --- | --- | :---: |")

                for s in series:
                    sid = _md_escape(s.get("serie_id"))
                    ruta = _md_escape(s.get("ruta") or s.get("nombre"))
                    nom_s = _md_escape(s.get("nombre"))
                    display_name = f"{nom_s} *(Ruta: {ruta})*" if ruta and ruta.lower() != nom_s.lower() else nom_s
                    unidad = _md_escape(s.get("unidad"))
                    frecuencia = _md_escape(s.get("frecuencia"))
                    lines.append(f"| `{sid}` | {display_name} | {unidad} | {frecuencia} |")

                lines.append("")
                lines.append("</details>")
                lines.append("")

        output_path = PROJECT_ROOT / "CATALOGO.md"
        output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return total_cuadros, total_series, output_path
    finally:
        await client.aclose()


def main() -> None:
    total_cuadros, total_series, output_path = asyncio.run(generate_catalog())
    print(
        f"[OK] Catálogo generado en {output_path.name}: "
        f"{total_cuadros} cuadros disponibles y {total_series} series indexadas."
    )


if __name__ == "__main__":
    main()

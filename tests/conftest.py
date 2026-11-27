# -*- coding: utf-8 -*-
"""Configuración de pytest: expone `src/` en `sys.path` para importar `bcedata_mcp`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

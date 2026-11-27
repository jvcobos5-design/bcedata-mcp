# -*- coding: utf-8 -*-
"""Pruebas unitarias para `bcedata_mcp.state` (catálogo, guardrails de flujo y sesiones)."""

from bcedata_mcp.state import (
    EmptyOperationsRegistry,
    FlowState,
    OperationsCatalog,
    SessionStore,
    parse_clasificador_label,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeCtx:
    def __init__(self, session_id=None) -> None:
        self.headers = {"mcp-session-id": session_id} if session_id else {}


SAMPLE_TREE = [
    {"num_nivel": 1, "id_grupo": None, "desc_clasificador": "3.  ESTADISTICAS DEL SECTOR EXTERNO"},
    {"num_nivel": 2, "id_grupo": None, "desc_clasificador": "3.2  Balanza de pagos:"},
    {"num_nivel": 3, "id_grupo": 71, "desc_clasificador": "3.2.3  Balanza Comercial - Cifras Mensuales"},
    {"num_nivel": 1, "id_grupo": None, "desc_clasificador": "4.  ESTADISTICAS DEL SECTOR REAL"},
    {"num_nivel": 2, "id_grupo": None, "desc_clasificador": "4.2  Precios, Salarios y Mercado Laboral:"},
    {"num_nivel": 3, "id_grupo": 63, "desc_clasificador": "4.2.1  Índice de Precios al Consumidor"},
]


def test_parse_clasificador_label():
    code, name = parse_clasificador_label("3.2.3  Balanza Comercial - Cifras Mensuales")
    assert code == "3.2.3"
    assert name == "Balanza Comercial - Cifras Mensuales"


def test_catalog_registers_tree_and_resolves_by_id_or_code():
    catalog = OperationsCatalog()
    ops = catalog.register_tree(SAMPLE_TREE)
    assert len(ops) == 2
    assert catalog.resolve("71")["codigo"] == "3.2.3"
    assert catalog.resolve("3.2.3")["operacion_id"] == "71"
    assert catalog.resolve("4.2.1")["operacion_id"] == "63"
    assert catalog.resolve("999") is None


def test_flow_state_blocks_step2_without_step1():
    catalog = OperationsCatalog()
    catalog.register_tree(SAMPLE_TREE)
    state = FlowState()

    resolved, err = state.verify_step2_operation("71", catalog)
    assert resolved is None
    assert err is not None
    assert err["error"].startswith("BLOCKED")
    assert err["required_step"] == 1


def test_flow_state_blocks_unregistered_operation_in_step2():
    catalog = OperationsCatalog()
    ops = catalog.register_tree(SAMPLE_TREE)
    state = FlowState()
    # Solo registramos la operación 71
    state.register_operations([ops[0]])

    # La operación 71 pasa
    resolved, err = state.verify_step2_operation("3.2.3", catalog)
    assert err is None
    assert resolved["operacion_id"] == "71"

    # La operación 63 (no devuelta en Paso 1) se bloquea
    resolved63, err63 = state.verify_step2_operation("63", catalog)
    assert resolved63 is None
    assert err63["error"].startswith("BLOCKED")
    assert err63["required_step"] == 1


def test_flow_state_blocks_invented_series_id_and_enforces_step3_before_step4():
    state = FlowState()
    sid = "71:Mensual:Millones de USD:MzA3Njo4ZjA3NDlkNGMxMWUxMjJl"

    # Antes del Paso 2 -> Bloqueado con required_step=2
    b3 = state.verify_series_flow(sid, 3)
    assert b3 is not None and b3["required_step"] == 2 and b3["error"].startswith("BLOCKED")

    # Completar Paso 2
    state.register_series([{"serie_id": sid, "operacion_id": "71", "nombre": "Total Exportaciones"}])
    assert state.verify_series_flow(sid, 3) is None

    # Intentar Paso 4 sin Paso 3 -> Bloqueado con required_step=3
    b4 = state.verify_series_flow(sid, 4)
    assert b4 is not None and b4["required_step"] == 3 and b4["error"].startswith("BLOCKED")

    # Completar Paso 3 -> Paso 4 desbloqueado
    state.register_metadata(sid, {"nombre": "Total Exportaciones", "unidad": "Millones de USD"})
    assert state.verify_series_flow(sid, 4) is None


def test_session_store_isolates_sessions_and_evicts_lru():
    store = SessionStore(max_sessions=2)
    s_a = store.get_state(FakeCtx("session-a"))
    s_b = store.get_state(FakeCtx("session-b"))
    assert s_a is not s_b

    store.get_state(FakeCtx("session-a"))  # Marca session-a como reciente
    store.get_state(FakeCtx("session-c"))  # Desaloja session-b
    assert store.get_state(FakeCtx("session-a")) is s_a
    assert len(store._sessions) == 2


def test_empty_operations_registry_expires():
    clock = FakeClock()
    reg = EmptyOperationsRegistry(ttl=50.0, clock=clock)
    reg.mark("71")
    assert reg.is_known_empty("71") is True
    clock.now = 50.0
    assert reg.is_known_empty("71") is False

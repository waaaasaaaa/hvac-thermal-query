"""一致性与性能测试（FR-101 验收、NFR-01）。"""

import time

import pytest

from app.core import state


def test_refrigerant_same_state_different_pairs():
    base = state.state_point("refrigerant", ("p", "t"), {"p": 800_000, "t": 278.15}, fluid="R410A")
    by_h = state.state_point("refrigerant", ("p", "h"), {"p": 800_000, "h": base["h_jkg"]}, fluid="R410A")
    by_s = state.state_point("refrigerant", ("p", "s"), {"p": 800_000, "s": base["s_jkgk"]}, fluid="R410A")
    assert by_h["t_k"] == pytest.approx(base["t_k"], abs=0.01)
    assert by_s["t_k"] == pytest.approx(base["t_k"], abs=0.01)
    assert by_h["h_jkg"] == pytest.approx(base["h_jkg"], rel=1e-6)


def test_refrigerant_two_phase_p_t_is_rejected():
    from app.core.errors import DomainError
    with pytest.raises(DomainError) as exc:
        state.state_point("refrigerant", ("p", "t"), {"p": 500_000, "t": 273.15}, fluid="R407C")
    assert exc.value.code == "TWO_PHASE_AMBIGUOUS"


def test_steam_same_state_different_pairs():
    base = state.state_point("steam", ("p", "t"), {"p": 1_000_000, "t": 473.15})
    by_h = state.state_point("steam", ("p", "h"), {"p": 1_000_000, "h": base["h_jkg"]})
    assert by_h["t_k"] == pytest.approx(base["t_k"], abs=0.01)


def test_moist_air_same_state_different_pairs():
    base = state.state_point("moist_air", ("t", "rh"), {"t": 299.15, "rh": 55})
    by_w = state.state_point("moist_air", ("t", "w"), {"t": 299.15, "w": base["w_kgkg"]})
    by_h = state.state_point("moist_air", ("h", "w"), {"h": base["h_jkg"], "w": base["w_kgkg"]})
    assert by_w["h_jkg"] == pytest.approx(base["h_jkg"], rel=1e-9)
    assert by_h["t_k"] == pytest.approx(base["t_k"], abs=1e-6)


def test_single_query_performance():
    # 预热，避免首次加载库的开销
    state.state_point("refrigerant", ("p", "t"), {"p": 800_000, "t": 278.15}, fluid="R410A")
    t0 = time.perf_counter()
    for _ in range(20):
        state.state_point("refrigerant", ("p", "t"), {"p": 800_000, "t": 278.15}, fluid="R410A")
    per_call = (time.perf_counter() - t0) / 20
    assert per_call < 0.1, f"单点查询耗时 {per_call * 1000:.1f} ms"
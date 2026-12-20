"""接口契约测试（API-01 ~ API-07）。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_health(client):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["versions"]["coolprop"]
    assert body["versions"]["data"]


def test_meta(client):
    r = client.get("/api/v1/meta")
    assert r.status_code == 200
    body = r.json()
    assert len(body["fluids"]) == 10
    assert "pressure" in body["units"]
    assert body["units"]["pressure"]["units"]
    assert body["duct"]["round_diameters_mm"]
    assert body["defaults"]["p_atm_pa"] == 101325
    assert any(m["medium"] == "air" for m in body["media"])
    for quantity in ("dynamic_viscosity", "kinematic_viscosity", "thermal_conductivity"):
        assert body["units"][quantity]["units"]


def test_units_convert(client):
    r = client.post("/api/v1/units/convert", json={
        "value": 1.0, "quantity": "power", "from_unit": "RT", "to_unit": "kW",
    })
    assert r.status_code == 200
    assert r.json()["value"] == pytest.approx(3.51685, rel=1e-4)


@pytest.mark.parametrize("quantity, from_unit, to_unit, expected", [
    ("dynamic_viscosity", "cP", "Pa*s", 0.001),
    ("dynamic_viscosity", "uPa*s", "Pa*s", 1e-6),
    ("kinematic_viscosity", "m2/h", "mm2/s", 1e6 / 3600),
    ("thermal_conductivity", "kcal/(h*m*C)", "W/(m*K)", 1.163),
])
def test_units_convert_transport_quantities(client, quantity, from_unit, to_unit, expected):
    r = client.post("/api/v1/units/convert", json={
        "value": 1.0, "quantity": quantity, "from_unit": from_unit, "to_unit": to_unit,
    })
    assert r.status_code == 200
    assert r.json()["value"] == pytest.approx(expected, rel=1e-9)


def test_state_moist_air(client):
    r = client.post("/api/v1/state/point", json={
        "medium": "moist_air", "pair": ["t", "rh"], "values": {"t": 293.15, "rh": 50},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["w_kgkg"] == pytest.approx(0.0072617, abs=5e-5)
    assert body["t_k"] == pytest.approx(293.15)
    assert body["versions"]["app"]


def test_state_refrigerant(client):
    r = client.post("/api/v1/state/point", json={
        "medium": "refrigerant", "fluid": "R410A", "pair": ["p", "t"],
        "values": {"p": 800000, "t": 278.15},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["medium"] == "refrigerant"
    assert body["phase"]
    assert body["h_jkg"] > 0


def test_state_steam(client):
    r = client.post("/api/v1/state/point", json={
        "medium": "steam", "pair": ["p", "t"], "values": {"p": 1000000, "t": 473.15},
    })
    assert r.status_code == 200
    assert r.json()["h_jkg"] > 2.7e6


def test_state_air(client):
    r = client.post("/api/v1/state/point", json={
        "medium": "air", "pair": ["p", "h"], "values": {"p": 101325, "h": 20117.76},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["medium"] == "air"
    assert body["t_k"] == pytest.approx(293.15, abs=0.01)
    assert body["rho_kgm3"] == pytest.approx(1.204, abs=0.002)
    assert 0.70 < body["pr"] < 0.72
    assert body["reference"]["name"].startswith("0 ℃")
    assert body["source"]
    assert body["versions"]["app"]


def test_state_air_rejects_ill_conditioned_pair(client):
    r = client.post("/api/v1/state/point", json={
        "medium": "air", "pair": ["t", "h"], "values": {"t": 293.15, "h": 20117.76},
    })
    assert r.status_code == 422
    assert r.json()["code"] == "PARAM_REDUNDANT"


def test_refrigerant_saturation(client):
    r = client.post("/api/v1/refrigerant/saturation", json={
        "fluid": "R134a", "by": "temperature", "value": 273.15,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["h_f_jkg"] == pytest.approx(200_000, rel=1e-4)
    assert body["reference"]["name"] == "IIR"


def test_refrigerant_pt_table(client):
    r = client.post("/api/v1/refrigerant/pt_table", json={
        "fluid": "R22", "by": "temperature", "start": 253.15, "end": 273.15, "step": 5,
    })
    assert r.status_code == 200
    assert len(r.json()["rows"]) == 5


def test_duct_size(client):
    r = client.post("/api/v1/duct/size", json={
        "q_m3s": 2.7777778, "shape": "round", "v_mps": 8.0,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["selected"]["label"] == "Φ710"
    assert body["selected"]["wall_thickness_mm"] > 0


def test_duct_air_correction(client):
    r = client.post("/api/v1/duct/size", json={
        "q_m3s": 2.7777778, "shape": "round", "v_mps": 6.0, "t_k": 313.15, "p_pa": 85000,
    })
    assert r.status_code == 200
    assert r.json()["settings"]["t_k"] == pytest.approx(313.15)


def test_duct_friction(client):
    r = client.post("/api/v1/duct/friction", json={"q_m3s": 2.7777778, "d_m": 0.63})
    assert r.status_code == 200
    assert r.json()["rm_pam"] == pytest.approx(1.2278, abs=0.01)


def test_duct_segment(client):
    r = client.post("/api/v1/duct/segment", json={
        "q_m3s": 2.7777778, "d_m": 0.63, "length_m": 30,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["rm_pam"] == pytest.approx(1.2278, abs=0.01)
    assert body["friction_pa"] == pytest.approx(body["rm_pam"] * 30, rel=1e-12)
    assert body["versions"]


def test_duct_segment_rect(client):
    r = client.post("/api/v1/duct/segment", json={
        "shape": "rect", "a_m": 1.0, "b_m": 0.5, "q_m3s": 2.7777778, "length_m": 10,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["dv_m"] == pytest.approx(2 * 1.0 * 0.5 / 1.5)
    assert body["friction_pa"] == pytest.approx(body["rm_pam"] * 10, rel=1e-12)
    assert body["versions"]


def test_duct_segment_errors(client):
    r = client.post("/api/v1/duct/segment", json={"q_m3s": 2.7777778, "d_m": 0.63})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "LENGTH_REQUIRED"
    assert body["message"]
    assert "detail" in body

    r = client.post("/api/v1/duct/segment", json={"q_m3s": 2.7777778, "d_m": 0.63, "length_m": 0})
    assert r.status_code == 422
    assert r.json()["code"] == "LENGTH_NONPOSITIVE"


def test_water_flow(client):
    r = client.post("/api/v1/water/flow", json={"q_kw": 100, "dt_k": 5, "usage": "chilled"})
    assert r.status_code == 200
    assert r.json()["g_m3h"] == pytest.approx(17.16, rel=0.01)


def test_water_pipe(client):
    r = client.post("/api/v1/water/pipe", json={
        "q_m3s": 17.16 / 3600, "material": "焊接钢管", "v_mps": 2.0,
    })
    assert r.status_code == 200
    assert r.json()["selected"]["label"] == "DN65"


def test_error_shape_422(client):
    r = client.post("/api/v1/refrigerant/superheated", json={
        "fluid": "R134a", "p_pa": 500000, "t_k": 280.0,
    })
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "SUPERHEAT_BELOW_SAT"
    assert body["message"]
    assert "detail" in body


def test_validation_error_shape(client):
    r = client.post("/api/v1/duct/size", json={"q_m3s": -1, "v_mps": 8})
    assert r.status_code == 422
    assert r.json()["code"] == "FLOW_NONPOSITIVE"


def test_openapi_covers_all_routes(client):
    r = client.get("/api/openapi.json")
    assert r.status_code == 200
    schema = r.json()
    paths = schema["paths"]
    for path in [
        "/api/v1/health", "/api/v1/meta", "/api/v1/state/point",
        "/api/v1/refrigerant/saturation", "/api/v1/refrigerant/superheated",
        "/api/v1/refrigerant/two_phase", "/api/v1/refrigerant/pt_table",
        "/api/v1/duct/size", "/api/v1/duct/friction", "/api/v1/duct/segment",
        "/api/v1/water/flow", "/api/v1/water/pipe",
        "/api/v1/steam/saturation", "/api/v1/units/convert",
        "/api/v1/lifecycle", "/api/v1/lifecycle/stream", "/api/v1/lifecycle/leave",
    ]:
        assert path in paths, path


def test_docs_available(client):
    assert client.get("/api/docs").status_code == 200


def test_static_frontend_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "暖通热力参数查询" in r.text
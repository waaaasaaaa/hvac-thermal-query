import json
import subprocess
import sys
from pathlib import Path

import pytest

import cli

CLI = Path(__file__).resolve().parents[1] / "cli.py"


def _success(capsys, *argv):
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert captured.err == ""
    return json.loads(captured.out)


def _failure(capsys, expected_code, *argv):
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    assert code == expected_code
    assert captured.out == ""
    return json.loads(captured.err)


def test_health_outputs_json(capsys):
    result = _success(capsys, "health")
    assert result["status"] == "ok"
    assert result["versions"]["app"] == "2.1.0"


def test_meta_discovers_state_pairs_and_fluids(capsys):
    result = _success(capsys, "meta")
    assert result["app"]["version"] == "2.1.0"
    assert any(row["fluid"] == "R134a" for row in result["fluids"])
    assert any(row["medium"] == "steam" for row in result["media"])


def test_steam_state_point(capsys):
    result = _success(
        capsys, "state", "--medium", "steam", "--pair", "p", "t",
        "--set", "p=101325", "--set", "t=373.15",
    )
    assert result["p_pa"] == pytest.approx(101325)
    assert result["t_k"] == pytest.approx(373.15)
    assert result["versions"]["data"]
    assert result["source"]


def test_moist_air_state_point(capsys):
    result = _success(
        capsys, "state", "--medium", "moist_air", "--pair", "t", "rh",
        "--set", "t=298.15", "--set", "rh=60",
    )
    assert result["rh_pct"] == pytest.approx(60)
    assert result["t_k"] == pytest.approx(298.15)


def test_air_state_point(capsys):
    result = _success(
        capsys, "state", "--medium", "air", "--pair", "p", "t",
        "--set", "p=101325", "--set", "t=293.15",
    )
    assert result["medium"] == "air"
    assert result["rho_kgm3"] == pytest.approx(1.204, abs=0.002)
    assert result["mu_pas"] > 0
    assert result["reference"]["name"]


def test_air_unsupported_pair_returns_calculation_error(capsys):
    """t+h 对干空气病态（近理想气体），不在参数对清单内，由 CLI 的参数对预检拒绝并列出可用组合。"""
    error = _failure(
        capsys, 1, "state", "--medium", "air", "--pair", "t", "h",
        "--set", "t=293.15", "--set", "h=20117.76",
    )
    assert error["code"] == "PARAM_COMBINATION_UNSUPPORTED"
    assert error["detail"]["allowed"] == [["p", "t"], ["p", "h"], ["p", "s"]]


def test_steam_saturation_and_table(capsys):
    point = _success(capsys, "steam", "saturation", "--by", "temperature", "--value", "373.15")
    assert point["p_sat_pa"] == pytest.approx(101418, rel=1e-4)
    table = _success(
        capsys, "steam", "table", "--by", "pressure",
        "--start", "100000", "--end", "300000", "--step", "100000",
    )
    assert len(table["rows"]) == 3
    assert table["rows"][0]["p_sat_pa"] == pytest.approx(100000)


def test_refrigerant_saturation_and_superheated(capsys):
    saturation = _success(
        capsys, "refrigerant", "saturation", "--fluid", "R134a",
        "--by", "temperature", "--value", "300",
    )
    assert saturation["t_bubble_k"] == pytest.approx(300)
    assert saturation["reference"]["name"] == "IIR"
    superheated = _success(
        capsys, "refrigerant", "superheated", "--fluid", "R134a",
        "--p-pa", "1000000", "--t-k", "320",
    )
    assert superheated["p_pa"] == pytest.approx(1000000)
    assert superheated["t_k"] == pytest.approx(320)


def test_invalid_set_arguments_return_usage_error(capsys):
    error = _failure(
        capsys, 2, "state", "--medium", "steam", "--pair", "p", "t",
        "--set", "p=101325", "--set", "p=100000",
    )
    assert error["code"] == "CLI_USAGE_ERROR"
    assert "重复" in error["message"]


def test_nonfinite_number_returns_json_usage_error(capsys):
    error = _failure(
        capsys, 2, "steam", "saturation", "--by", "temperature", "--value", "nan",
    )
    assert error["code"] == "CLI_USAGE_ERROR"
    assert "有限数" in error["message"]


def test_domain_error_returns_calculation_error(capsys):
    error = _failure(
        capsys, 1, "steam", "saturation", "--by", "temperature", "--value", "1",
    )
    assert error["code"] == "STEAM_T_OUT_OF_RANGE"


def test_cli_runs_from_another_working_directory(tmp_path):
    completed = subprocess.run(
        [
            sys.executable, str(CLI), "steam", "saturation",
            "--by", "temperature", "--value", "373.15",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert json.loads(completed.stdout)["t_sat_k"] == pytest.approx(373.15)

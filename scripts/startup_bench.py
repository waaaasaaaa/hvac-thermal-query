"""启动计时（启动提速方案 第 5.1 节）。

用法：
    python scripts/startup_bench.py                     # 打包版，5 次，不弹浏览器
    python scripts/startup_bench.py --runs 3
    python scripts/startup_bench.py --browser           # 真实打开浏览器，测到浏览器发起首个请求
    python scripts/startup_bench.py --source            # 跑源码入口 desktop.py（非打包版）

测的是本机热缓存场景；重启后的冷启动需另行测量并单列，不与本表数字混用。
"""

from __future__ import annotations

import argparse
import json
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOIST_AIR = {
    "medium": "moist_air", "pair": ["t", "rh"], "values": {"t": 293.15, "rh": 50}, "p_atm_pa": 101325.0,
}
REFRIGERANT = {
    "medium": "refrigerant", "fluid": "R134a", "pair": ["p", "t"],
    "values": {"p": 350000.0, "t": 293.15}, "reference": "IIR",
}


def wait_listening(port: int, deadline_s: float) -> float:
    """返回进程启动后端口可连接的秒数；超时返回 nan。"""
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < deadline_s:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return time.perf_counter() - t0
        except OSError:
            time.sleep(0.005)
    return float("nan")


def wait_browser_request(port: int, deadline_s: float) -> float:
    """用 netstat 探测浏览器对该端口建立的连接，精度约 ±0.1 s。"""
    t0 = time.perf_counter()
    needle = f"127.0.0.1:{port}"
    while time.perf_counter() - t0 < deadline_s:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
        ).stdout
        for line in out.splitlines():
            if needle in line and "LISTENING" not in line and "ESTABLISHED" in line:
                return time.perf_counter() - t0
        time.sleep(0.05)
    return float("nan")


def http(method: str, url: str, body: dict | None = None) -> tuple[float, int]:
    t0 = time.perf_counter()
    req = urllib.request.Request(
        url, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = resp.read()
    return (time.perf_counter() - t0) * 1000.0, len(payload)


def one_run(cmd: list[str], port: int, args, deadline_s: float) -> dict:
    launched = time.perf_counter()
    proc = subprocess.Popen(cmd)
    try:
        listen = wait_listening(port, deadline_s)
        row = {"启动→端口可访问": listen * 1000}
        if not args.browser:
            # 不弹浏览器时由本脚本代发首屏请求，测应用侧完整链路
            for label, method, path, body in [
                ("GET /", "GET", "/", None),
                ("/api/v1/meta", "GET", "/api/v1/meta", None),
                ("状态点·湿空气", "POST", "/api/v1/state/point", MOIST_AIR),
                ("状态点·制冷剂", "POST", "/api/v1/state/point", REFRIGERANT),
            ]:
                try:
                    ms, _ = http(method, f"http://127.0.0.1:{port}{path}", body)
                except Exception as exc:  # 服务没起来等异常都要留下记录
                    ms = float("nan")
                    print(f"    {label} 失败：{exc}")
                row[label] = ms
        else:
            row["启动→浏览器发起首个请求"] = wait_browser_request(port, deadline_s) * 1000
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(args.gap)
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=str(ROOT / "dist" / "HVACThermoQuery" / "HVACThermoQuery.exe"))
    ap.add_argument("--source", action="store_true", help="用 desktop.py 入口代替打包版")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--port", type=int, default=49876)
    ap.add_argument("--browser", action="store_true", help="让程序真的打开默认浏览器")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--gap", type=float, default=1.5, help="两次运行之间的间隔秒数")
    args = ap.parse_args()

    python = ROOT / ".venv" / "Scripts" / "python.exe"
    if args.source:
        cmd = [str(python), str(ROOT / "desktop.py"), "--no-browser", "--port", str(args.port)]
        if args.browser:
            cmd = [str(python), str(ROOT / "desktop.py"), "--port", str(args.port)]
    else:
        exe = Path(args.exe)
        if not exe.exists():
            print(f"找不到打包入口：{exe}（先执行 pyinstaller --noconfirm --clean hvac.spec）")
            return 2
        cmd = [str(exe), "--port", str(args.port)]
        if not args.browser:
            cmd.append("--no-browser")

    print(f"目标：{' '.join(cmd)}")
    print(f"运行 {args.runs} 次，端口 {args.port}，模式 {'浏览器' if args.browser else '无浏览器'}\n")
    rows = []
    for i in range(args.runs):
        row = one_run(cmd, args.port, args, args.timeout)
        rows.append(row)
        print(f"run {i + 1}: " + "  ".join(f"{k}={v:.0f} ms" for k, v in row.items()))

    print("\n中位数：")
    for key in rows[0]:
        values = [r[key] for r in rows if r[key] == r[key]]
        if values:
            print(f"  {key:24} {statistics.median(values):8.0f} ms   (min {min(values):.0f} / max {max(values):.0f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

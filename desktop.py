"""打包入口（PyInstaller）：随机端口启动并打开浏览器（BE-12）。

调试时可指定 --port 与 --no-browser。
"""

import argparse
import os
import sys
from pathlib import Path

# 窗口模式（console=False）下 sys.stdout/stderr 为 None，先重定向到空设备，
# 避免 print / uvicorn 日志写入时抛异常导致启动即失败。
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

if getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(sys._MEIPASS)))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from app.main import serve  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0, help="0 表示随机端口")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    serve(port=args.port, open_browser=not args.no_browser)
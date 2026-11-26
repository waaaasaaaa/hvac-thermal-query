# PyInstaller one-folder 打包（BE-12）
# 构建：.venv\Scripts\pyinstaller.exe --noconfirm --clean hvac.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)

coolprop_datas, coolprop_binaries, coolprop_hidden = collect_all("CoolProp")

# CoolProp.pyd 依赖 site-packages/coolprop.libs 下重命名的 MSVC 运行库，需放到 pyd 同目录
import glob
coolprop_libs = [
    (p, "CoolProp")
    for p in glob.glob(str(ROOT / ".venv" / "Lib" / "site-packages" / "coolprop.libs" / "*.dll"))
]
coolprop_hidden = [h for h in coolprop_hidden if not h.startswith("CoolProp.tests")]

datas = [
    (str(ROOT / "frontend"), "frontend"),
    (str(ROOT / "backend" / "app" / "core" / "data"), "app/core/data"),
]
datas += coolprop_datas

hiddenimports = (
    collect_submodules("uvicorn")
    + [
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "uvicorn.lifespan.off",
    ]
    # 运行期改为 coolprop_rt 动态导入，静态分析看不到，必须显式声明
    + ["CoolProp", "CoolProp.CoolProp"]
    + coolprop_hidden
)

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT / "backend")],
    binaries=coolprop_binaries + coolprop_libs,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="HVACThermoQuery",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="HVACThermoQuery",
)
# -*- mode: python ; coding: utf-8 -*-
"""AstraTrade AI PyInstaller onedir 打包配置。

构建（需先安装 UI 依赖）：
    uv sync --extra ui
    uv run pyinstaller packaging/astra_trade.spec --clean --noconfirm

输出：dist/AstraTrade/，入口 dist/AstraTrade/AstraTrade.exe。
默认 console=False：启动不显示控制台，日志写入 %LOCALAPPDATA%\AstraTrade\logs。
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

# SPECPATH 是 spec 文件所在目录（packaging/），其父目录才是仓库根目录。
ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
ASSETS = SRC / "astra_trade" / "desktop" / "assets"
# 多尺寸（16-256）应用图标，同时用于 exe 资源与运行期窗口/托盘。
APP_ICON = ASSETS / "app_icon.ico"

datas = [
    (str(ROOT / "alembic.ini"), "."),
    (str(SRC / "astra_trade" / "backend" / "infra" / "db" / "migrations"), "src/astra_trade/backend/infra/db/migrations"),
    (str(SRC / "astra_trade" / "backend" / "modules" / "agent" / "prompts" / "builtin"), "src/astra_trade/backend/modules/agent/prompts/builtin"),
    (str(ASSETS), "src/astra_trade/desktop/assets"),
]

hiddenimports = collect_submodules("astra_trade") + collect_submodules("talib") + [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "aiosqlite",
    "sqlalchemy.dialects.sqlite.aiosqlite",
    "croniter",
    # 对话模式（chat extra，可选依赖按需打包）
    "trafilatura",
    "pypdf",
    "docx",
    "openpyxl",
    "markdown_it",
    "jinja2",
    "langgraph.checkpoint.sqlite",
    "langgraph.checkpoint.sqlite.aio",
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pandas", "scipy"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AstraTrade",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    # 窗口版无控制台：异常不弹对话框，退出码与崩溃由后台服务日志记录。
    disable_windowed_traceback=True,
    icon=str(APP_ICON),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="AstraTrade",
)

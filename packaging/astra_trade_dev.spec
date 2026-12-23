# -*- mode: python ; coding: utf-8 -*-
"""AstraTrade AI 开发包 PyInstaller onedir 配置。

用途：生成 ``AstraTrade-dev.exe``，运行时使用仓库下的 ``data/`` 与 ``logs/``，
直接复用开发环境的数据库、本地密钥与日志，便于对比开发环境与打包环境行为。

构建（需先安装 UI 依赖）：
    build.bat dev
    # 等价于：uv run pyinstaller packaging/astra_trade_dev.spec --clean --noconfirm

输出：dist/AstraTrade-dev/，入口 dist/AstraTrade-dev/AstraTrade-dev.exe。
console=True：保留一个控制台，日志同时输出到控制台与仓库 logs/。

注意：开发包与开发环境共用同一数据目录，不能同时运行（端口与单实例锁冲突）。
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

# SPECPATH 是 spec 文件所在目录（packaging/），其父目录才是仓库根目录。
ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
ASSETS = SRC / "astra_trade" / "desktop" / "assets"
APP_ICON = ASSETS / "app_icon.ico"

# 构建时记录仓库根目录，运行时由 dev_runtime_hook.py 读取。
DEV_ROOT_FILE = ROOT / "build" / "dev_bundle" / "dev_root.txt"
DEV_ROOT_FILE.parent.mkdir(parents=True, exist_ok=True)
DEV_ROOT_FILE.write_text(str(ROOT), encoding="utf-8")

datas = [
    (str(ROOT / "alembic.ini"), "."),
    (str(SRC / "astra_trade" / "backend" / "infra" / "db" / "migrations"), "src/astra_trade/backend/infra/db/migrations"),
    (str(SRC / "astra_trade" / "backend" / "modules" / "agent" / "prompts" / "builtin"), "src/astra_trade/backend/modules/agent/prompts/builtin"),
    (str(ASSETS), "src/astra_trade/desktop/assets"),
    (str(DEV_ROOT_FILE), "."),
]

hiddenimports = collect_submodules("astra_trade") + collect_submodules("talib") + [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "aiosqlite",
    "sqlalchemy.dialects.sqlite.aiosqlite",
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
    runtime_hooks=[str(ROOT / "packaging" / "dev_runtime_hook.py")],
    excludes=["tkinter", "matplotlib", "pandas", "scipy"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AstraTrade-dev",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    icon=str(APP_ICON),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="AstraTrade-dev",
)

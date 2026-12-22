r"""开发环境与打包环境下的文件路径工具。

路径策略：

- 开发模式：使用仓库根目录下的 ``data/`` 与 ``logs/``，方便查看和调试。
- PyInstaller 打包模式：使用 ``%LOCALAPPDATA%\AstraTrade``，避免写入安装目录。
- 开发包：通过 ``ASTRA_DATA_ROOT`` 显式指定数据根（见 ``packaging/dev_runtime_hook.py``）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 打包后在用户本地应用数据目录下使用的文件夹名。
APP_DIR_NAME = "AstraTrade"
# 显式指定数据根目录；开发包用它把数据与日志指向仓库目录。
DATA_ROOT_ENV = "ASTRA_DATA_ROOT"


def is_frozen() -> bool:
    """判断当前是否运行在 PyInstaller 打包环境中。"""
    # PyInstaller 会向 sys 注入 frozen=True。
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    """返回开发模式下的仓库根目录。

    当前文件位于 ``<root>/src/astra_trade/backend/common/paths.py``，
    因此向上 3 层即为仓库根目录。
    """
    return Path(__file__).resolve().parents[4]


def resource_root() -> Path:
    """返回只读资源根目录（Alembic 配置、迁移脚本、图标等）。

    打包后 PyInstaller 把资源解压到 ``sys._MEIPASS``；开发模式使用仓库根目录。
    """
    if is_frozen():
        bundled = getattr(sys, "_MEIPASS", None)
        if bundled:
            return Path(bundled)
        return Path(sys.executable).resolve().parent
    return project_root()


def _base_dir() -> Path:
    """返回运行数据的基础目录（开发目录或用户本地应用数据目录）。"""
    override = os.environ.get(DATA_ROOT_ENV, "").strip()
    if override:
        # 开发包在启动时写入该变量，使 data/ 与 logs/ 都落在仓库目录。
        return Path(override).expanduser()
    if is_frozen():
        # 打包环境优先使用 Windows 的 LOCALAPPDATA。
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / APP_DIR_NAME
        # 非 Windows 或环境变量缺失时的兜底目录。
        return Path.home() / f".{APP_DIR_NAME.lower()}"

    # 开发环境直接落在仓库根目录。
    return project_root()


def data_dir() -> Path:
    """返回数据库等运行数据目录。"""
    return _base_dir() / "data"


def logs_dir() -> Path:
    """返回日志文件目录。"""
    return _base_dir() / "logs"


def ensure_runtime_dirs() -> None:
    """确保运行所需的 data/ 与 logs/ 目录存在。"""
    data_dir().mkdir(parents=True, exist_ok=True)
    logs_dir().mkdir(parents=True, exist_ok=True)

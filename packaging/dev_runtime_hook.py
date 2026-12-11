"""开发包运行时钩子：把数据根指向构建时的仓库目录。

开发包（AstraTrade-dev）通过 ``ASTRA_DATA_ROOT`` 让 ``data/`` 与 ``logs/`` 落在
仓库目录，从而复用开发环境的数据库、本地密钥与日志；正式包不包含本钩子。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _apply_data_root() -> None:
    """从打包内标记文件读取仓库根目录并写入环境变量。"""
    bundled = getattr(sys, "_MEIPASS", None)
    if not bundled:
        return
    try:
        root = (Path(bundled) / "dev_root.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return
    # 用户显式设置的环境变量优先，便于临时切换到其它数据目录。
    if root and not os.environ.get("ASTRA_DATA_ROOT", "").strip():
        os.environ["ASTRA_DATA_ROOT"] = root


# 开发包默认把日志同时输出到控制台，并让子进程共享同一个控制台窗口。
os.environ.setdefault("ASTRA_LOG_CONSOLE", "true")

_apply_data_root()

"""PyInstaller 打包入口。

双常驻进程模型：仅支持 ``backend``、``desktop`` 两个角色，缺省为 ``launcher``。
"""

from __future__ import annotations

import sys


def main() -> int:
    """按 ``--role`` 运行对应进程。"""
    argv = sys.argv[1:]
    role = _take_role(argv)
    if role == "backend":
        from astra_trade.backend.main import main as backend_main

        return backend_main(argv)
    if role == "desktop":
        from astra_trade.desktop.main import main as desktop_main

        return desktop_main()
    from astra_trade.launcher.main import main as launcher_main

    return launcher_main(argv)


def _take_role(argv: list[str]) -> str:
    """从参数中提取并移除 ``--role``。"""
    if "--role" in argv:
        index = argv.index("--role")
        if index + 1 < len(argv):
            role = argv[index + 1]
            del argv[index : index + 2]
            return role
    return ""


if __name__ == "__main__":
    raise SystemExit(main())

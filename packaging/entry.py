"""PyInstaller 打包入口。

开发模式通过 ``python -m ...`` 启动各角色；打包后统一由本入口按
``--role`` 分发，避免依赖已不存在的 Python 解释器。
"""

from __future__ import annotations

import sys


def main() -> int:
    """按 ``--role`` 运行对应进程。"""
    argv = sys.argv[1:]
    role = _take_role(argv)
    if role == "supervisor":
        from astra_trade.apps.supervisor.main import main as supervisor_main

        return supervisor_main(argv)
    if role == "agent":
        from astra_trade.apps.agent.main import main as agent_main

        return agent_main(argv)
    if role == "worker":
        from astra_trade.apps.worker.main import main as worker_main

        return worker_main(argv)
    if role == "intel":
        from astra_trade.apps.intel.main import main as intel_main

        return intel_main(argv)
    if role == "desktop":
        from astra_trade.apps.desktop.app import main as desktop_main

        return desktop_main()
    from astra_trade.apps.launcher.main import main as launcher_main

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

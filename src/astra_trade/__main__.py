"""模块入口：``python -m astra_trade``。

默认交给 Launcher 处理。后续 Launcher 负责：
1. 环境与配置检查；
2. 启动或连接 Supervisor；
3. 打开桌面 UI。
"""

from __future__ import annotations

from astra_trade.apps.launcher.main import main

if __name__ == "__main__":
    # 把 main() 的返回值转换为进程退出码，便于脚本或父进程判断启动结果。
    raise SystemExit(main())

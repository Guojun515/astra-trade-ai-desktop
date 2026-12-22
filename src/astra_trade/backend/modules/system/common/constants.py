"""系统模块共享常量。"""

from __future__ import annotations

# 系统清理支持的动作：内存残留 / K 线历史。
CLEANUP_SCOPES: tuple[str, ...] = ("memory", "market_history")

# 裁剪 K 线历史时，保留天数必须落在合理区间，避免手误把当天数据删光。
KEEP_DAYS_MIN = 1
KEEP_DAYS_MAX = 3650
DEFAULT_MARKET_HISTORY_KEEP_DAYS = 90

# 定期清理 job 默认每小时执行一次。
DEFAULT_CLEANUP_INTERVAL_SECONDS = 3600.0
SYSTEM_CLEANUP_JOB_NAME = "system.cleanup"

__all__ = [
    "CLEANUP_SCOPES",
    "DEFAULT_CLEANUP_INTERVAL_SECONDS",
    "DEFAULT_MARKET_HISTORY_KEEP_DAYS",
    "KEEP_DAYS_MAX",
    "KEEP_DAYS_MIN",
    "SYSTEM_CLEANUP_JOB_NAME",
]

"""进程重启策略（Phase 2 使用）。

采用指数退避，避免进程崩溃后高频重启拖垮系统。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RestartPolicy:
    """重启策略参数。

    Attributes:
        max_retries: 连续失败的最大重试次数。
        base_delay_seconds: 首次重试等待秒数。
        max_delay_seconds: 退避等待上限。
        reset_after_seconds: 稳定运行超过该时长后重置失败计数。
    """

    max_retries: int = 5
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    reset_after_seconds: float = 300.0


def compute_restart_delay(policy: RestartPolicy, attempt: int) -> float:
    """计算第 N 次重启前的等待时间。

    公式：``min(base * 2^attempt, max)``。
    ``attempt`` 从 0 开始，负数按 0 处理。

    Args:
        policy: 重启策略。
        attempt: 第几次重试，从 0 开始。

    Returns:
        本次重试前应等待的秒数。
    """
    exponent = max(attempt, 0)
    delay = policy.base_delay_seconds * float(2**exponent)
    return float(min(delay, policy.max_delay_seconds))


def should_give_up(policy: RestartPolicy, attempts: int) -> bool:
    """连续重启次数达到上限时，放弃自动重启，避免崩溃循环。

    Args:
        policy: 重启策略。
        attempts: 当前连续重启次数。

    Returns:
        达到上限时返回 True。
    """
    return attempts >= max(policy.max_retries, 0)

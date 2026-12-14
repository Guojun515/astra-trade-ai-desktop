"""重启退避策略测试。"""

from __future__ import annotations

from astra_trade.apps.supervisor.restart import (
    RestartPolicy,
    compute_restart_delay,
    should_give_up,
)


def test_restart_delay_grows_exponentially() -> None:
    """验证重启延迟按尝试次数以 2 的幂次增长。"""
    policy = RestartPolicy(base_delay_seconds=1.0, max_delay_seconds=30.0)

    assert compute_restart_delay(policy, 0) == 1.0
    assert compute_restart_delay(policy, 1) == 2.0
    assert compute_restart_delay(policy, 2) == 4.0
    assert compute_restart_delay(policy, 3) == 8.0


def test_restart_delay_is_capped() -> None:
    """验证指数增长的延迟不会超过策略配置的最大值。"""
    policy = RestartPolicy(base_delay_seconds=1.0, max_delay_seconds=8.0)
    assert compute_restart_delay(policy, 10) == 8.0


def test_negative_attempt_is_treated_as_zero() -> None:
    """验证负的尝试次数被当作零次处理，返回基础延迟。"""
    policy = RestartPolicy(base_delay_seconds=2.0, max_delay_seconds=30.0)
    assert compute_restart_delay(policy, -1) == 2.0


def test_give_up_after_max_retries() -> None:
    """验证达到最大重试次数后应放弃重启。"""
    policy = RestartPolicy(max_retries=3)

    assert should_give_up(policy, 0) is False
    assert should_give_up(policy, 2) is False
    assert should_give_up(policy, 3) is True
    assert should_give_up(policy, 4) is True

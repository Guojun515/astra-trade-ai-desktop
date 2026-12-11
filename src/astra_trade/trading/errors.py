"""交易领域异常。"""

from __future__ import annotations


class TradingError(Exception):
    """交易领域异常基类。"""


class InvalidOrderTransition(TradingError):
    """订单状态流转不合法。"""


class IdempotencyConflict(TradingError):
    """相同幂等键对应了不同的下单请求。"""


class TradingPausedError(TradingError):
    """交易已暂停，禁止产生新的风险敞口。"""


class RiskRejectedError(TradingError):
    """被风控拒绝。"""


class AdapterRejectedError(TradingError):
    """交易所明确拒绝订单。"""


class AdapterUnavailableError(TradingError):
    """交易所在提交过程中不可用，订单状态未知。"""


__all__ = [
    "AdapterRejectedError",
    "AdapterUnavailableError",
    "IdempotencyConflict",
    "InvalidOrderTransition",
    "RiskRejectedError",
    "TradingError",
    "TradingPausedError",
]

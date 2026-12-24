"""HTX 交易对精度与下单规则测试。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxValidationError
from astra_trade.backend.modules.exchange.adapters.htx.common.symbols import (
    HtxContract,
    HtxSymbolCache,
    decimal_places,
    round_to_step,
)

BTC_CONTRACT = {
    "symbol": "BTC",
    "contract_code": "BTC-USDT",
    "contract_size": 0.001,
    "price_tick": 0.1,
    "contract_status": 1,
    "support_margin_mode": "all",
    "business_type": "swap",
}


def test_decimal_places() -> None:
    """验证按十进制刻度计算小数位数。"""
    assert decimal_places(Decimal("0.1")) == 1
    assert decimal_places(Decimal("0.001")) == 3
    assert decimal_places(Decimal("1")) == 0


def test_round_to_step_rounds_down() -> None:
    """验证按步长向下取整，不产生超过原值的数量。"""
    assert round_to_step(Decimal("46387.94"), Decimal("0.1")) == Decimal("46387.9")
    assert round_to_step(Decimal("1.9"), Decimal("1")) == Decimal("1")


def test_from_api_and_symbol_info() -> None:
    """验证合约响应解析出精度、可交易状态与保证金模式，并可转换为通用交易对。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    assert contract.contract_code == "BTC-USDT"
    assert contract.contract_size == Decimal("0.001")
    assert contract.price_tick == Decimal("0.1")
    assert contract.price_precision == 1
    assert contract.volume_precision == 0
    assert contract.is_tradable
    assert contract.supports_margin_mode("cross")

    symbol = contract.to_symbol_info()
    assert symbol.symbol == "BTC-USDT"
    assert symbol.price_precision == 1
    assert symbol.amount_precision == 0
    assert symbol.min_order_amount == Decimal("1")


def test_normalize_price_and_volume() -> None:
    """验证价格按最小变动价位取整、数量按合约步长取整。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    assert contract.normalize_price(Decimal("46387.94")) == Decimal("46387.9")
    assert contract.normalize_volume(Decimal("3.9")) == Decimal("3")


def test_volume_below_one_contract_rejected() -> None:
    """验证数量不足一张合约时抛出校验错误。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    with pytest.raises(HtxValidationError):
        contract.normalize_volume(Decimal("0.5"))


def test_validate_limit_order() -> None:
    """验证限价单校验后返回规整的价格与数量。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    price, volume = contract.validate_order(
        order_type="limit",
        price=Decimal("46387.94"),
        volume=Decimal("2.8"),
    )
    assert price == Decimal("46387.9")
    assert volume == Decimal("2")


def test_limit_order_requires_price() -> None:
    """验证限价单缺少价格时抛出校验错误。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    with pytest.raises(HtxValidationError):
        contract.validate_order(order_type="limit", price=None, volume=Decimal("1"))


def test_market_order_rejects_price() -> None:
    """验证市价单携带价格时抛出校验错误。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    with pytest.raises(HtxValidationError):
        contract.validate_order(order_type="market", price=Decimal("100"), volume=Decimal("1"))


def test_untradable_contract_rejected() -> None:
    """验证已停止交易的合约在下单校验时被拒绝。"""
    payload = dict(BTC_CONTRACT)
    payload["contract_status"] = 0
    contract = HtxContract.from_api(payload)
    with pytest.raises(HtxValidationError):
        contract.validate_order(order_type="market", price=None, volume=Decimal("1"))


def test_symbol_cache() -> None:
    """验证交易对缓存忽略大小写查询，并在缺失时抛出校验错误。"""
    contract = HtxContract.from_api(BTC_CONTRACT)
    cache = HtxSymbolCache([contract])
    assert len(cache) == 1
    assert cache.get("btc-usdt") is contract
    assert cache.require("BTC-USDT") is contract
    with pytest.raises(HtxValidationError):
        cache.require("ETH-USDT")

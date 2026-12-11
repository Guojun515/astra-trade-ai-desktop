"""HTX 响应模型解析测试。"""

from __future__ import annotations

from decimal import Decimal

from astra_trade.exchange.htx.transport.models import (
    HtxAccountBalance,
    HtxAssetMode,
    HtxCancelResult,
    HtxLeverage,
    HtxOrder,
    HtxOrderDetail,
    HtxPlaceOrderResult,
    HtxPosition,
    HtxPositionMode,
    HtxRiskLimit,
)


def test_parse_balance() -> None:
    """验证账户余额响应能解析为 Decimal，并按币种查询可用资金。"""
    balance = HtxAccountBalance.from_api(
        {
            "state": "normal",
            "equity": "100.5",
            "available_margin": "80",
            "profit_unreal": "1.5",
            "initial_margin": "20",
            "maintenance_margin": "2",
            "created_time": 1700000000000,
            "updated_time": 1700000001000,
            "details": [
                {
                    "currency": "USDT",
                    "equity": "100.5",
                    "available": "80",
                    "withdraw_available": "70",
                    "profit_unreal": "1.5",
                    "initial_margin": "20",
                    "maintenance_margin": "2",
                    "isolated_equity": "0",
                }
            ],
        }
    )
    assert balance.equity == Decimal("100.5")
    assert balance.available_for("usdt") == Decimal("80")
    assert balance.detail("BTC") is None


def test_balance_falls_back_to_usdt_detail() -> None:
    """逐仓账户顶层 equity 为 0 时，用 USDT 明细权益兜底。"""
    balance = HtxAccountBalance.from_api(
        {
            "state": "normal",
            "equity": "0",
            "available_margin": "0",
            "profit_unreal": "0",
            "initial_margin": "0",
            "maintenance_margin": "0",
            "created_time": 1700000000000,
            "updated_time": 1700000001000,
            "details": [
                {
                    "currency": "USDT",
                    "equity": "0",
                    "available": "34.83471002",
                    "withdraw_available": "0",
                    "profit_unreal": "-0.12",
                    "initial_margin": "5.5",
                    "maintenance_margin": "0.4",
                    "isolated_equity": "34.95",
                }
            ],
        }
    )
    # 全仓 0 + 逐仓 34.95，真实账户权益不再显示为 0。
    assert balance.equity == Decimal("34.95")
    assert balance.available_margin == Decimal("34.83471002")
    assert balance.available_for("USDT") == Decimal("34.83471002")
    assert balance.initial_margin == Decimal("5.5")
    assert balance.maintenance_margin == Decimal("0.4")
    assert balance.profit_unreal == Decimal("-0.12")


def test_parse_position() -> None:
    """验证仓位响应中的价格、数量与杠杆字段被正确解析。"""
    position = HtxPosition.from_api(
        {
            "contract_code": "BTC-USDT",
            "position_side": "both",
            "direction": "buy",
            "margin_mode": "cross",
            "open_avg_price": "60547.9",
            "volume": "1",
            "available": "1",
            "lever_rate": 10,
            "liquidation_price": "-102094.84",
            "initial_margin": "6.05",
            "maintenance_margin": "0.20",
            "profit_unreal": "0.0328",
            "profit_rate": "0.0054",
            "margin_rate": "0.0012",
            "last_price": "60591.4",
            "mark_price": "60580.7",
            "state": "normal",
        }
    )
    assert position.contract_code == "BTC-USDT"
    assert position.volume == Decimal("1")
    assert position.lever_rate == 10
    assert position.liquidation_price == Decimal("-102094.84")
    assert position.mark_price == Decimal("60580.7")


def test_parse_order() -> None:
    """验证订单响应中的价格、只减仓标记与毫秒时间戳被正确解析。"""
    order = HtxOrder.from_api(
        {
            "order_id": "1519705236917489664",
            "client_order_id": "1519705236917489664",
            "contract_code": "BTC-USDT",
            "side": "buy",
            "position_side": "both",
            "type": "limit",
            "state": "new",
            "margin_mode": "cross",
            "price": "40000",
            "volume": "1",
            "trade_volume": "0",
            "trade_avg_price": "0",
            "trade_turnover": "0",
            "fee": "0",
            "profit": "0",
            "reduce_only": False,
            "time_in_force": "gtc",
            "created_time": "1782367563239",
            "updated_time": "1782367563239",
        }
    )
    assert order.order_id == "1519705236917489664"
    assert order.price == Decimal("40000")
    assert order.reduce_only is False
    assert order.created_time_ms == 1782367563239


def test_parse_order_detail_fills() -> None:
    """验证订单详情能解析出订单主体以及其中的成交明细。"""
    detail = HtxOrderDetail.from_api(
        {
            "order_id": "1",
            "contract_code": "BTC-USDT",
            "volume": "1",
            "price": "100",
            "total_page": 1,
            "current_page": 1,
            "total_size": 1,
            "trades": [
                {
                    "trade_id": "99",
                    "order_id": "1",
                    "contract_code": "BTC-USDT",
                    "side": "buy",
                    "position_side": "both",
                    "role": "taker",
                    "trade_price": "100.5",
                    "trade_volume": "1",
                    "trade_turnover": "100.5",
                    "trade_fee": "-0.05",
                    "profit": "0",
                    "fee_currency": "USDT",
                    "created_time": "1700000000000",
                }
            ],
        }
    )
    assert detail.order.order_id == "1"
    assert len(detail.fills) == 1
    assert detail.fills[0].trade_price == Decimal("100.5")
    assert detail.fills[0].role == "taker"


def test_parse_place_order_result() -> None:
    """验证下单结果能解析出系统订单号与客户端订单号。"""
    result = HtxPlaceOrderResult.from_api({"order_id": "123", "client_order_id": "456"})
    assert result.order_id == "123"
    assert result.client_order_id == "456"


def test_parse_cancel_single() -> None:
    """验证单个撤单响应被记为成功且没有失败项。"""
    result = HtxCancelResult.from_api({"order_id": "123", "client_order_id": "456"})
    assert result.successes == ("123",)
    assert result.failures == ()
    assert result.all_succeeded


def test_parse_cancel_legacy_style() -> None:
    """验证旧版批量撤单响应能拆分成功订单号与失败原因。"""
    result = HtxCancelResult.from_api(
        {
            "successes": "1,2",
            "errors": [{"order_id": "3", "err_code": 1032, "err_msg": "not found"}],
        }
    )
    assert result.successes == ("1", "2")
    assert len(result.failures) == 1
    assert result.failures[0].code == "1032"
    assert not result.all_succeeded


def test_parse_cancel_all_list() -> None:
    """验证批量撤单列表响应按状态码区分成功与失败订单。"""
    result = HtxCancelResult.from_api(
        [
            {"order_id": "1", "code": 200, "message": "Success"},
            {"order_id": "2", "code": 1032, "message": "order not exist"},
        ]
    )
    assert result.successes == ("1",)
    assert result.failures[0].order_id == "2"


def test_parse_modes_and_limits() -> None:
    """验证资产模式、持仓模式、杠杆与风险限额等配置类响应能被正确解析。"""
    assert HtxAssetMode.from_get_api({"asset_mode": 1}).mode == 1
    assert HtxAssetMode.from_set_api({"assets_mode": 2}).mode == 2
    assert HtxPositionMode.from_api({"position_mode": "dual_side"}).mode == "dual_side"

    leverage = HtxLeverage.from_api(
        {
            "contract_code": "BTC-USDT",
            "margin_mode": "cross",
            "position_side": "both",
            "lever_rate": 10,
            "available_lever": ["1", "5", "10"],
        }
    )
    assert leverage.lever_rate == 10
    assert leverage.available_levers == (1, 5, 10)

    risk = HtxRiskLimit.from_api(
        {
            "contract_code": "BTC-USDT",
            "margin_mode": "cross",
            "position_side": "both",
            "max_lever": "125",
            "maintenance_margin_rate": "0.004",
            "max_volume": "1000",
            "min_volume": "1",
            "volume_unit": "cont",
        }
    )
    assert risk.max_lever == Decimal("125")
    assert risk.min_volume == Decimal("1")

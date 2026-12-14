"""HTX V5 响应模型与解析器。

这些模型贴近 HTX 原始字段，负责把字符串数字转成 Decimal、
把缺失字段归一化。上层交易语义适配器在此基础上再转换为统一领域模型。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

JsonMapping = Mapping[str, Any]


def as_mapping(value: object) -> JsonMapping:
    """把对象转换为只读映射，非映射返回空字典。"""
    if isinstance(value, Mapping):
        return value
    return {}


def as_sequence(value: object) -> list[object]:
    """把对象转换为列表，非序列返回空列表。"""
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return []


def as_text(value: object, default: str = "") -> str:
    """转换为字符串，None 使用默认值。"""
    if value is None:
        return default
    return str(value)


def as_int(value: object, default: int = 0) -> int:
    """转换为整数，失败时使用默认值。"""
    if value is None or value == "":
        return default
    try:
        return int(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return default


def optional_int(value: object) -> int | None:
    """转换为可空整数。"""
    if value is None or value == "":
        return None
    try:
        return int(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None


def as_decimal(value: object, default: Decimal = Decimal("0")) -> Decimal:
    """转换为 Decimal，失败时使用默认值。"""
    if value is None or value == "":
        return default
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default
    return result if result.is_finite() else default


def optional_decimal(value: object) -> Decimal | None:
    """转换为可空 Decimal；空值返回 None。"""
    if value is None or value == "":
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def as_bool(value: object, default: bool = False) -> bool:
    """转换 HTX 的布尔值（支持 true/false 与 1/0）。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no", ""}:
        return False
    return default


@dataclass(frozen=True, slots=True)
class HtxBalanceDetail:
    """账户余额中的单币种明细。

    Attributes:
        currency: 币种，例如 ``USDT``。
        equity: 权益。
        available: 可用余额。
        withdraw_available: 可提现余额。
        profit_unreal: 未实现盈亏。
        initial_margin: 初始保证金。
        maintenance_margin: 维持保证金。
        isolated_equity: 逐仓权益。
    """

    currency: str
    equity: Decimal
    available: Decimal
    withdraw_available: Decimal
    profit_unreal: Decimal
    initial_margin: Decimal
    maintenance_margin: Decimal
    isolated_equity: Decimal

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxBalanceDetail:
        """从 HTX 余额明细记录构造模型。

        Args:
            payload: HTX 返回的单条明细。

        Returns:
            解析后的余额明细。
        """
        return cls(
            currency=as_text(payload.get("currency")),
            equity=as_decimal(payload.get("equity")),
            available=as_decimal(payload.get("available")),
            withdraw_available=as_decimal(payload.get("withdraw_available")),
            profit_unreal=as_decimal(payload.get("profit_unreal")),
            initial_margin=as_decimal(payload.get("initial_margin")),
            maintenance_margin=as_decimal(payload.get("maintenance_margin")),
            isolated_equity=as_decimal(payload.get("isolated_equity")),
        )


@dataclass(frozen=True, slots=True)
class HtxAccountBalance:
    """V5 账户余额。

    Attributes:
        state: 账户状态。
        equity: 账户总权益。
        available_margin: 可用保证金。
        profit_unreal: 未实现盈亏。
        initial_margin: 初始保证金。
        maintenance_margin: 维持保证金。
        details: 各币种余额明细。
        created_time_ms: 创建时间（UTC Unix 毫秒）。
        updated_time_ms: 更新时间（UTC Unix 毫秒）。
    """

    state: str
    equity: Decimal
    available_margin: Decimal
    profit_unreal: Decimal
    initial_margin: Decimal
    maintenance_margin: Decimal
    details: tuple[HtxBalanceDetail, ...]
    created_time_ms: int
    updated_time_ms: int

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxAccountBalance:
        """从 HTX 余额响应构造账户余额模型。

        Args:
            payload: HTX ``/v5/account/balance`` 返回的 ``data``。

        Returns:
            解析后的账户余额。

        Note:
            逐仓模式下 HTX 顶层 ``equity``/``available_margin`` 可能为 0，
            资金全在 ``details`` 的 USDT 明细里；此时用明细兜底，
            避免仪表盘把真实账户权益显示成 0。
        """
        details = tuple(
            HtxBalanceDetail.from_api(as_mapping(item))
            for item in as_sequence(payload.get("details"))
        )
        usdt = next(
            (item for item in details if item.currency.upper() == "USDT"),
            None,
        )
        equity = as_decimal(payload.get("equity"))
        if equity == 0 and usdt is not None:
            equity = usdt.equity + usdt.isolated_equity
        available_margin = as_decimal(payload.get("available_margin"))
        if available_margin == 0 and usdt is not None:
            available_margin = usdt.available
        profit_unreal = as_decimal(payload.get("profit_unreal"))
        if profit_unreal == 0 and usdt is not None:
            profit_unreal = usdt.profit_unreal
        initial_margin = as_decimal(payload.get("initial_margin"))
        if initial_margin == 0 and usdt is not None:
            initial_margin = usdt.initial_margin
        maintenance_margin = as_decimal(payload.get("maintenance_margin"))
        if maintenance_margin == 0 and usdt is not None:
            maintenance_margin = usdt.maintenance_margin
        return cls(
            state=as_text(payload.get("state")),
            equity=equity,
            available_margin=available_margin,
            profit_unreal=profit_unreal,
            initial_margin=initial_margin,
            maintenance_margin=maintenance_margin,
            details=details,
            created_time_ms=as_int(payload.get("created_time")),
            updated_time_ms=as_int(payload.get("updated_time")),
        )

    def detail(self, currency: str) -> HtxBalanceDetail | None:
        """按币种读取余额明细。

        Args:
            currency: 币种，大小写不敏感。

        Returns:
            命中的明细；不存在时返回 None。
        """
        upper = currency.upper()
        for item in self.details:
            if item.currency.upper() == upper:
                return item
        return None

    def available_for(self, currency: str) -> Decimal:
        """读取指定币种的可用余额。

        Args:
            currency: 币种，大小写不敏感。

        Returns:
            可用余额；币种不存在时返回 0。
        """
        item = self.detail(currency)
        return item.available if item is not None else Decimal("0")

    def free_margin(self) -> Decimal:
        """计算真正可用的保证金（权益减去已占用的初始保证金）。

        实测 HTX 顶层 ``available_margin`` 与 USDT 明细的 ``available``
        在已持仓账户上会等于 ``equity``（没有扣除已占用保证金），直接
        当作可用资金会把下单能力高估一个数量级。这里改用
        ``equity - initial_margin`` 推导，语义与模拟盘一致。

        Returns:
            可用保证金；结果小于 0 时返回 0。
        """
        free = self.equity - self.initial_margin
        return free if free > 0 else Decimal("0")


@dataclass(frozen=True, slots=True)
class HtxPosition:
    """V5 持仓。

    Attributes:
        contract_code: 合约代码。
        position_side: 持仓方向：``long``、``short`` 或 ``both``。
        direction: 交易所返回的原始方向。
        margin_mode: 保证金模式。
        volume: 持仓张数。
        available: 可平仓张数。
        open_avg_price: 开仓均价。
        lever_rate: 杠杆倍数。
        liquidation_price: 强平价格；未知时为 None。
        initial_margin: 初始保证金。
        maintenance_margin: 维持保证金。
        profit_unreal: 未实现盈亏。
        profit_rate: 收益率。
        margin_rate: 保证金率。
        last_price: 最新成交价。
        mark_price: 标记价格。
        state: 持仓状态。
    """

    contract_code: str
    position_side: str
    direction: str
    margin_mode: str
    volume: Decimal
    available: Decimal
    open_avg_price: Decimal
    lever_rate: int
    liquidation_price: Decimal | None
    initial_margin: Decimal
    maintenance_margin: Decimal
    profit_unreal: Decimal
    profit_rate: Decimal
    margin_rate: Decimal
    last_price: Decimal | None
    mark_price: Decimal | None
    state: str

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxPosition:
        """从 HTX 持仓记录构造模型。

        Args:
            payload: HTX 返回的单条持仓。

        Returns:
            解析后的持仓。
        """
        return cls(
            contract_code=as_text(payload.get("contract_code")),
            position_side=as_text(payload.get("position_side"), "both"),
            direction=as_text(payload.get("direction")),
            margin_mode=as_text(payload.get("margin_mode")),
            volume=as_decimal(payload.get("volume")),
            available=as_decimal(payload.get("available")),
            open_avg_price=as_decimal(payload.get("open_avg_price")),
            lever_rate=as_int(payload.get("lever_rate")),
            liquidation_price=optional_decimal(payload.get("liquidation_price")),
            initial_margin=as_decimal(payload.get("initial_margin")),
            maintenance_margin=as_decimal(payload.get("maintenance_margin")),
            profit_unreal=as_decimal(payload.get("profit_unreal")),
            profit_rate=as_decimal(payload.get("profit_rate")),
            margin_rate=as_decimal(payload.get("margin_rate")),
            last_price=optional_decimal(payload.get("last_price")),
            mark_price=optional_decimal(payload.get("mark_price")),
            state=as_text(payload.get("state")),
        )


@dataclass(frozen=True, slots=True)
class HtxOrder:
    """V5 订单快照。

    Attributes:
        order_id: 交易所订单 ID。
        client_order_id: 客户端订单 ID。
        contract_code: 合约代码。
        side: 买卖方向：``buy`` 或 ``sell``。
        position_side: 持仓方向：``long``、``short`` 或 ``both``。
        order_type: 订单类型。
        state: 订单状态。
        margin_mode: 保证金模式。
        price: 委托价格；市价单为 None。
        volume: 委托张数。
        trade_volume: 已成交张数。
        trade_avg_price: 成交均价。
        trade_turnover: 成交金额。
        fee: 手续费。
        profit: 盈亏。
        reduce_only: 是否只减仓。
        time_in_force: 有效期策略。
        created_time_ms: 创建时间（UTC Unix 毫秒）。
        updated_time_ms: 更新时间（UTC Unix 毫秒）。
        raw: 原始响应，便于排查字段缺失。
    """

    order_id: str
    client_order_id: str
    contract_code: str
    side: str
    position_side: str
    order_type: str
    state: str
    margin_mode: str
    price: Decimal | None
    volume: Decimal
    trade_volume: Decimal
    trade_avg_price: Decimal
    trade_turnover: Decimal
    fee: Decimal
    profit: Decimal
    reduce_only: bool
    time_in_force: str
    created_time_ms: int
    updated_time_ms: int
    raw: JsonMapping = field(default_factory=dict)

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxOrder:
        """从 HTX 订单记录构造模型。

        Args:
            payload: HTX 返回的单条订单。

        Returns:
            解析后的订单快照。
        """
        return cls(
            order_id=as_text(payload.get("order_id")),
            client_order_id=as_text(payload.get("client_order_id")),
            contract_code=as_text(payload.get("contract_code")),
            side=as_text(payload.get("side")),
            position_side=as_text(payload.get("position_side"), "both"),
            order_type=as_text(payload.get("type")),
            state=as_text(payload.get("state")),
            margin_mode=as_text(payload.get("margin_mode")),
            price=optional_decimal(payload.get("price")),
            volume=as_decimal(payload.get("volume")),
            trade_volume=as_decimal(payload.get("trade_volume")),
            trade_avg_price=as_decimal(payload.get("trade_avg_price")),
            trade_turnover=as_decimal(payload.get("trade_turnover")),
            fee=as_decimal(payload.get("fee")),
            profit=as_decimal(payload.get("profit")),
            reduce_only=as_bool(payload.get("reduce_only")),
            time_in_force=as_text(payload.get("time_in_force")),
            created_time_ms=as_int(payload.get("created_time")),
            updated_time_ms=as_int(payload.get("updated_time")),
            raw=dict(payload),
        )


@dataclass(frozen=True, slots=True)
class HtxFill:
    """订单成交明细。

    Attributes:
        trade_id: 成交 ID。
        order_id: 所属订单 ID。
        contract_code: 合约代码。
        side: 买卖方向。
        position_side: 持仓方向。
        role: 成交角色：``maker`` 或 ``taker``。
        trade_price: 成交价格。
        trade_volume: 成交张数。
        trade_turnover: 成交金额。
        trade_fee: 手续费。
        profit: 盈亏。
        fee_currency: 手续费币种。
        created_time_ms: 成交时间（UTC Unix 毫秒）。
    """

    trade_id: str
    order_id: str
    contract_code: str
    side: str
    position_side: str
    role: str
    trade_price: Decimal
    trade_volume: Decimal
    trade_turnover: Decimal
    trade_fee: Decimal
    profit: Decimal
    fee_currency: str
    created_time_ms: int

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxFill:
        """从 HTX 成交记录构造模型。

        Args:
            payload: HTX 返回的单条成交。

        Returns:
            解析后的成交明细。
        """
        return cls(
            trade_id=as_text(payload.get("trade_id")),
            order_id=as_text(payload.get("order_id")),
            contract_code=as_text(payload.get("contract_code")),
            side=as_text(payload.get("side")),
            position_side=as_text(payload.get("position_side"), "both"),
            role=as_text(payload.get("role")),
            trade_price=as_decimal(payload.get("trade_price")),
            trade_volume=as_decimal(payload.get("trade_volume")),
            trade_turnover=as_decimal(payload.get("trade_turnover")),
            trade_fee=as_decimal(payload.get("trade_fee")),
            profit=as_decimal(payload.get("profit")),
            fee_currency=as_text(payload.get("fee_currency")),
            created_time_ms=as_int(payload.get("created_time")),
        )


@dataclass(frozen=True, slots=True)
class HtxOrderDetail:
    """订单详情与成交列表。

    Attributes:
        order: 订单快照。
        fills: 该订单的成交明细。
        total_page: 总页数。
        current_page: 当前页。
        total_size: 总记录数。
    """

    order: HtxOrder
    fills: tuple[HtxFill, ...]
    total_page: int
    current_page: int
    total_size: int

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxOrderDetail:
        """从 HTX 订单详情响应构造模型。

        Args:
            payload: HTX ``/v5/trade/order/details`` 返回的 ``data``。

        Returns:
            解析后的订单详情。
        """
        fills = tuple(
            HtxFill.from_api(as_mapping(item)) for item in as_sequence(payload.get("trades"))
        )
        return cls(
            order=HtxOrder.from_api(payload),
            fills=fills,
            total_page=as_int(payload.get("total_page"), 1),
            current_page=as_int(payload.get("current_page"), 1),
            total_size=as_int(payload.get("total_size")),
        )


@dataclass(frozen=True, slots=True)
class HtxPlaceOrderResult:
    """下单结果。

    Attributes:
        order_id: 交易所订单 ID。
        client_order_id: 客户端订单 ID。
    """

    order_id: str
    client_order_id: str

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxPlaceOrderResult:
        """从 HTX 下单响应构造结果。

        Args:
            payload: HTX 下单接口返回的 ``data``。

        Returns:
            解析后的下单结果。
        """
        return cls(
            order_id=as_text(payload.get("order_id")),
            client_order_id=as_text(payload.get("client_order_id")),
        )


@dataclass(frozen=True, slots=True)
class HtxCancelFailure:
    """撤单失败项。

    Attributes:
        order_id: 撤单失败的订单 ID。
        code: 交易所错误码。
        message: 交易所错误信息。
    """

    order_id: str
    code: str
    message: str

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxCancelFailure:
        """从 HTX 撤单错误记录构造失败项。

        Args:
            payload: HTX 返回的单条错误记录。

        Returns:
            解析后的撤单失败项。
        """
        return cls(
            order_id=as_text(payload.get("order_id")),
            code=as_text(payload.get("err_code") or payload.get("code")),
            message=as_text(payload.get("err_msg") or payload.get("message")),
        )


@dataclass(frozen=True, slots=True)
class HtxCancelResult:
    """撤单结果。

    兼容两种返回：

    - 单笔/批量撤单：``{"order_id": "...", "client_order_id": "..."}``
      或 ``{"successes": "id1,id2", "errors": [...]}``；
    - 全部撤单：``data`` 为逐单结果数组。

    Attributes:
        successes: 撤单成功的订单 ID。
        failures: 撤单失败的订单及原因。
    """

    successes: tuple[str, ...]
    failures: tuple[HtxCancelFailure, ...]

    @classmethod
    def from_api(cls, data: object) -> HtxCancelResult:
        """从 HTX 撤单响应构造结果。

        Args:
            data: 单笔、批量或全部撤单接口返回的 ``data``。

        Returns:
            归一化后的撤单结果。
        """
        successes: list[str] = []
        failures: list[HtxCancelFailure] = []

        if isinstance(data, Mapping):
            raw_successes = as_text(data.get("successes"))
            if raw_successes:
                successes.extend(item for item in raw_successes.split(",") if item)
            failures.extend(
                HtxCancelFailure.from_api(as_mapping(item))
                for item in as_sequence(data.get("errors"))
            )
            # 单笔撤单成功：data 直接是订单信息。
            order_id = as_text(data.get("order_id") or data.get("client_order_id"))
            code = as_text(data.get("code"))
            if order_id and not raw_successes:
                if code and code != "200":
                    failures.append(HtxCancelFailure.from_api(data))
                else:
                    successes.append(order_id)
            return cls(successes=tuple(successes), failures=tuple(failures))

        for item in as_sequence(data):
            result = as_mapping(item)
            code = as_text(result.get("code") or result.get("err_code"))
            order_id = as_text(result.get("order_id") or result.get("client_order_id"))
            if code and code != "200":
                failures.append(HtxCancelFailure.from_api(result))
            elif order_id:
                successes.append(order_id)
        return cls(successes=tuple(successes), failures=tuple(failures))

    @property
    def all_succeeded(self) -> bool:
        """是否所有撤单请求都成功。"""
        return bool(self.successes) and not self.failures


@dataclass(frozen=True, slots=True)
class HtxAssetMode:
    """资产模式。0=单币种旧模式，1=多币种，2=单币种新模式。

    Attributes:
        mode: 资产模式编号。
    """

    mode: int

    @classmethod
    def from_get_api(cls, payload: JsonMapping) -> HtxAssetMode:
        """解析查询资产模式的响应。

        Args:
            payload: ``/v5/account/asset_mode`` 返回的 ``data``。

        Returns:
            解析后的资产模式。
        """
        return cls(mode=as_int(payload.get("asset_mode")))

    @classmethod
    def from_set_api(cls, payload: JsonMapping) -> HtxAssetMode:
        """解析设置资产模式的响应。

        Args:
            payload: 设置资产模式接口返回的 ``data``。

        Returns:
            解析后的资产模式。
        """
        return cls(mode=as_int(payload.get("assets_mode")))


@dataclass(frozen=True, slots=True)
class HtxPositionMode:
    """持仓模式：单边 ``single_side`` 或双向 ``dual_side``。

    Attributes:
        mode: 持仓模式字符串。
    """

    mode: str

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxPositionMode:
        """解析持仓模式。

        Args:
            payload: 持仓模式接口返回的 ``data``。

        Returns:
            解析后的持仓模式。
        """
        return cls(mode=as_text(payload.get("position_mode")))


@dataclass(frozen=True, slots=True)
class HtxLeverage:
    """杠杆设置。

    Attributes:
        contract_code: 合约代码。
        margin_mode: 保证金模式。
        position_side: 持仓方向。
        lever_rate: 当前杠杆倍数。
        available_levers: 可用的杠杆倍数列表。
    """

    contract_code: str
    margin_mode: str
    position_side: str
    lever_rate: int
    available_levers: tuple[int, ...] = ()

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxLeverage:
        """解析杠杆设置与可用杠杆列表。

        Args:
            payload: 杠杆接口返回的 ``data``。

        Returns:
            解析后的杠杆设置。
        """
        raw_available = payload.get("available_lever")
        available: list[int] = []
        if isinstance(raw_available, str):
            available = [as_int(item) for item in raw_available.split(",") if item]
        else:
            available = [as_int(item) for item in as_sequence(raw_available) if item is not None]
        return cls(
            contract_code=as_text(payload.get("contract_code")),
            margin_mode=as_text(payload.get("margin_mode")),
            position_side=as_text(payload.get("position_side"), "both"),
            lever_rate=as_int(payload.get("lever_rate")),
            available_levers=tuple(item for item in available if item > 0),
        )


@dataclass(frozen=True, slots=True)
class HtxRiskLimit:
    """风险限额。

    Attributes:
        contract_code: 合约代码。
        margin_mode: 保证金模式。
        position_side: 持仓方向。
        max_lever: 该档位允许的最大杠杆。
        maintenance_margin_rate: 维持保证金率。
        max_volume: 该档位的最大持仓张数。
        min_volume: 该档位的最小持仓张数。
        volume_unit: 数量单位。
    """

    contract_code: str
    margin_mode: str
    position_side: str
    max_lever: Decimal
    maintenance_margin_rate: Decimal
    max_volume: Decimal
    min_volume: Decimal
    volume_unit: str

    @classmethod
    def from_api(cls, payload: JsonMapping) -> HtxRiskLimit:
        """解析风险限额档位。

        Args:
            payload: 风险限额接口返回的单条记录。

        Returns:
            解析后的风险限额。
        """
        return cls(
            contract_code=as_text(payload.get("contract_code")),
            margin_mode=as_text(payload.get("margin_mode")),
            position_side=as_text(payload.get("position_side"), "both"),
            max_lever=as_decimal(payload.get("max_lever")),
            maintenance_margin_rate=as_decimal(payload.get("maintenance_margin_rate")),
            max_volume=as_decimal(payload.get("max_volume")),
            min_volume=as_decimal(payload.get("min_volume")),
            volume_unit=as_text(payload.get("volume_unit")),
        )

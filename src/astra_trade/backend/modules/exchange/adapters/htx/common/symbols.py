"""HTX 交易对元数据、精度与最小下单规则。

HTX USDT 本位永续合约的下单数量单位是“张”（contract），
因此 ``volume`` 必须是正整数；价格必须是 ``price_tick`` 的整数倍。
``swap_contract_info`` 没有直接提供最小下单量，官方规则是至少 1 张。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxValidationError
from astra_trade.backend.modules.exchange.models.dto import SymbolInfo

# HTX 合约状态：1 表示可交易。
CONTRACT_STATUS_AVAILABLE = 1
# 一张合约是最小下单单位。
MIN_CONTRACT_VOLUME = Decimal("1")
PERPETUAL_BUSINESS_TYPE = "swap"


def to_decimal(value: object, *, field: str = "value") -> Decimal:
    """把 HTX 返回的数字或字符串安全转换为 Decimal。

    Args:
        value: 原始值，通常是字符串或数字。
        field: 字段名，用于生成错误信息。

    Returns:
        转换后的有限 Decimal。

    Raises:
        HtxValidationError: 值不是合法数字或不是有限数。
    """
    if isinstance(value, Decimal):
        result = value
    else:
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise HtxValidationError(f"{field} 不是合法数字: {value!r}") from exc
    if not result.is_finite():
        raise HtxValidationError(f"{field} 必须是有限数字: {value!r}")
    return result


def decimal_places(step: Decimal) -> int:
    """返回价格步长对应的小数位数，例如 0.1 -> 1。

    Args:
        step: 价格步长。

    Returns:
        小数位数；无法确定时返回 0。
    """
    exponent = step.as_tuple().exponent
    if not isinstance(exponent, int):
        return 0
    return max(0, -exponent)


def round_to_step(value: Decimal, step: Decimal, *, rounding: str = ROUND_DOWN) -> Decimal:
    """把数值对齐到步长。

    Args:
        value: 待对齐的数值。
        step: 步长，必须大于 0。
        rounding: 舍入模式，默认向下取整。

    Returns:
        对齐后的数值。

    Raises:
        HtxValidationError: 步长不是正数。
    """
    if step <= 0:
        raise HtxValidationError("步长必须大于 0")
    units = (value / step).to_integral_value(rounding=rounding)
    return units * step


@dataclass(frozen=True, slots=True)
class HtxContract:
    """HTX 合约静态规则。

    Attributes:
        contract_code: 合约代码，例如 ``BTC-USDT``。
        contract_size: 每张合约对应的币数量。
        price_tick: 最小价格变动单位。
        min_volume: 最小下单张数。
        max_volume: 最大下单张数，未知时为 None。
        support_margin_mode: 支持的保证金模式，``all`` 表示全部。
        contract_status: 合约状态，1 为可交易。
        business_type: 业务类型，永续为 ``swap``。
    """

    contract_code: str
    contract_size: Decimal
    price_tick: Decimal
    min_volume: Decimal = MIN_CONTRACT_VOLUME
    max_volume: Decimal | None = None
    support_margin_mode: str = "all"
    contract_status: int = CONTRACT_STATUS_AVAILABLE
    business_type: str = PERPETUAL_BUSINESS_TYPE

    @property
    def price_precision(self) -> int:
        """价格小数位数。"""
        return decimal_places(self.price_tick)

    @property
    def volume_precision(self) -> int:
        """数量小数位数；HTX 合约为 0。"""
        return 0

    @property
    def is_tradable(self) -> bool:
        """合约当前是否可交易。"""
        return self.contract_status == CONTRACT_STATUS_AVAILABLE

    def supports_margin_mode(self, margin_mode: str) -> bool:
        """判断合约是否支持指定保证金模式。

        Args:
            margin_mode: 保证金模式，例如 ``cross`` 或 ``isolated``。

        Returns:
            合约声明支持全部模式或与指定模式一致时返回 True。
        """
        return self.support_margin_mode == "all" or self.support_margin_mode == margin_mode

    def normalize_price(self, price: Decimal, *, rounding: str = ROUND_DOWN) -> Decimal:
        """把价格对齐到 ``price_tick``。

        Args:
            price: 原始价格，必须大于 0。
            rounding: 舍入模式，默认向下取整。

        Returns:
            对齐后的价格。

        Raises:
            HtxValidationError: 价格不是正数或无法转换。
        """
        value = to_decimal(price, field="price")
        if value <= 0:
            raise HtxValidationError("价格必须大于 0")
        return round_to_step(value, self.price_tick, rounding=rounding)

    def normalize_volume(self, volume: Decimal) -> Decimal:
        """把下单张数对齐为整数张，并校验最小/最大限制。

        Args:
            volume: 原始下单张数。

        Returns:
            向下取整后的整数张数。

        Raises:
            HtxValidationError: 数量不是正数，或超出最小/最大限制。
        """
        value = to_decimal(volume, field="volume")
        if value <= 0:
            raise HtxValidationError("下单数量必须大于 0")
        normalized = round_to_step(value, MIN_CONTRACT_VOLUME, rounding=ROUND_DOWN)
        if normalized < self.min_volume:
            raise HtxValidationError(f"{self.contract_code} 最小下单数量为 {self.min_volume} 张")
        if self.max_volume is not None and normalized > self.max_volume:
            raise HtxValidationError(f"{self.contract_code} 最大下单数量为 {self.max_volume} 张")
        return normalized

    def validate_order(
        self,
        *,
        order_type: str,
        price: Decimal | None,
        volume: Decimal,
    ) -> tuple[Decimal | None, Decimal]:
        """校验并规范化下单参数。

        Args:
            order_type: 订单类型：``market``、``limit`` 或 ``post_only``。
            price: 原始价格；市价单必须为 None。
            volume: 原始下单张数。

        Returns:
            ``(normalized_price, normalized_volume)``；市价单的 price 为 None。

        Raises:
            HtxValidationError: 合约不可交易或参数不满足下单规则。
        """
        if not self.is_tradable:
            raise HtxValidationError(f"{self.contract_code} 当前不可交易")
        normalized_volume = self.normalize_volume(volume)
        if order_type == "market":
            if price is not None:
                raise HtxValidationError("市价单不能指定价格")
            return None, normalized_volume
        if order_type not in {"limit", "post_only"}:
            raise HtxValidationError(f"不支持的订单类型: {order_type!r}")
        if price is None:
            raise HtxValidationError(f"{order_type} 订单必须指定价格")
        return self.normalize_price(price), normalized_volume

    def to_symbol_info(self) -> SymbolInfo:
        """转换为与交易所无关的行情模型。"""
        return SymbolInfo(
            symbol=self.contract_code,
            price_precision=self.price_precision,
            amount_precision=self.volume_precision,
            min_order_amount=self.min_volume,
        )

    @classmethod
    def from_api(cls, payload: Mapping[str, object]) -> HtxContract:
        """从 ``swap_contract_info`` 单条记录构造合约规则。

        Args:
            payload: HTX 合约信息中的单条记录。

        Returns:
            解析后的合约规则。

        Raises:
            HtxValidationError: 缺少合约代码或字段取值非法。
        """
        contract_code = str(payload.get("contract_code") or "")
        if not contract_code:
            raise HtxValidationError("合约记录缺少 contract_code")
        raw_status = payload.get("contract_status", CONTRACT_STATUS_AVAILABLE)
        try:
            status = int(str(raw_status))
        except (TypeError, ValueError) as exc:
            raise HtxValidationError(f"contract_status 非法: {raw_status!r}") from exc
        return cls(
            contract_code=contract_code,
            contract_size=to_decimal(payload.get("contract_size", "0"), field="contract_size"),
            price_tick=to_decimal(payload.get("price_tick", "0"), field="price_tick"),
            support_margin_mode=str(payload.get("support_margin_mode") or "all"),
            contract_status=status,
            business_type=str(payload.get("business_type") or PERPETUAL_BUSINESS_TYPE),
        )


class HtxSymbolCache:
    """进程内合约规则缓存。"""

    def __init__(self, contracts: Iterable[HtxContract] = ()) -> None:
        """初始化合约缓存。

        Args:
            contracts: 初始合约规则集合。
        """
        self._contracts: dict[str, HtxContract] = {}
        self.update(contracts)

    def update(self, contracts: Iterable[HtxContract]) -> None:
        """写入或刷新合约规则。

        Args:
            contracts: 待写入的合约规则集合。
        """
        for contract in contracts:
            self._contracts[contract.contract_code.upper()] = contract

    def get(self, contract_code: str) -> HtxContract | None:
        """读取合约规则，未命中返回 None。

        Args:
            contract_code: 合约代码，大小写不敏感。

        Returns:
            命中的合约规则；未命中时返回 None。
        """
        return self._contracts.get(contract_code.upper())

    def require(self, contract_code: str) -> HtxContract:
        """读取合约规则，未命中抛出校验错误。

        Args:
            contract_code: 合约代码，大小写不敏感。

        Returns:
            命中的合约规则。

        Raises:
            HtxValidationError: 缓存中不存在该合约。
        """
        contract = self.get(contract_code)
        if contract is None:
            raise HtxValidationError(f"未找到合约规则: {contract_code}")
        return contract

    def __len__(self) -> int:
        """返回缓存中的合约数量。"""
        return len(self._contracts)

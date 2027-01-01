"""HTX REST 账户、杠杆、风险限额与连通性检查混入。"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.exchange.adapters.htx.client.rest_market import _compact
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxAccountBalance,
    HtxAssetMode,
    HtxConfig,
    HtxLeverage,
    HtxOrder,
    HtxPosition,
    HtxPositionMode,
    HtxRiskLimit,
    HtxValidationError,
    RateLimitKind,
    as_mapping,
    as_sequence,
)


@dataclass(frozen=True, slots=True)
class HtxEndpointCheck:
    """单个端点检查结果。"""

    name: str
    ok: bool
    detail: str
    latency_ms: int | None = None


@dataclass(frozen=True, slots=True)
class HtxConnectivityResult:
    """REST 连通性与凭证检查结果。"""

    rest_ok: bool
    credentials_configured: bool
    demo: bool
    server_time_ms: int | None
    checks: tuple[HtxEndpointCheck, ...]

    @property
    def ok(self) -> bool:
        """所有已执行的检查是否通过。"""
        return self.rest_ok and all(item.ok for item in self.checks)


@dataclass(frozen=True, slots=True)
class HtxPermissionCheck:
    """API Key 权限检查结果。"""

    account_read: bool
    position_read: bool
    order_read: bool
    trade_unknown: bool
    errors: tuple[str, ...]

    @property
    def read_ok(self) -> bool:
        """读权限是否全部可用。"""
        return self.account_read and self.position_read and self.order_read


class HtxRestAccountMixin:
    """为 ``HtxRestClient`` 提供账户资产、杠杆、风险限额与权限检测能力。"""

    if TYPE_CHECKING:
        config: HtxConfig

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            params: Mapping[str, object] | None = None,
            body: Mapping[str, object] | None = None,
            private: bool = False,
            kind: RateLimitKind | None = None,
            retryable: bool | None = None,
        ) -> Mapping[str, Any]: ...
        async def get_server_time(self) -> int:
            """获取服务器时间（由 ``HtxRestMarketMixin`` 提供）。"""
            ...

        async def get_open_orders(
            self,
            *,
            contract_code: str | None = None,
            margin_mode: str | None = None,
            order_id: str | None = None,
            client_order_id: str | None = None,
            offset: int | None = None,
            limit: int | None = None,
            direct: str | None = None,
        ) -> list[HtxOrder]:
            """查询未完成订单（由 ``HtxRestTradeMixin`` 提供）。"""
            ...

    async def get_asset_mode(self) -> HtxAssetMode:
        """查询资产模式。"""
        payload = await self._request_json(
            "GET", "/v5/account/asset_mode", private=True, kind="read"
        )
        return HtxAssetMode.from_get_api(as_mapping(payload.get("data")))

    async def set_asset_mode(self, mode: int) -> HtxAssetMode:
        """设置资产模式（0=单币种旧模式，1=多币种，2=单币种新模式）。"""
        if mode not in {0, 1, 2}:
            raise HtxValidationError("资产模式必须是 0、1 或 2")
        payload = await self._request_json(
            "POST",
            "/v5/account/asset_mode",
            body={"assets_mode": mode},
            private=True,
            kind="trade",
        )
        return HtxAssetMode.from_set_api(as_mapping(payload.get("data")))

    async def get_balance(self) -> HtxAccountBalance:
        """查询统一账户余额。"""
        payload = await self._request_json("GET", "/v5/account/balance", private=True, kind="read")
        return HtxAccountBalance.from_api(as_mapping(payload.get("data")))

    async def get_positions(self, contract_code: str | None = None) -> list[HtxPosition]:
        """查询当前持仓。"""
        payload = await self._request_json(
            "GET",
            "/v5/trade/position/opens",
            params=_compact({"contract_code": contract_code}),
            private=True,
            kind="read",
        )
        return [HtxPosition.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def get_leverage(
        self,
        *,
        contract_code: str | None = None,
        margin_mode: str | None = None,
        position_side: str | None = None,
    ) -> list[HtxLeverage]:
        """查询杠杆设置。"""
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/position/lever", params=params, private=True, kind="read"
        )
        return [HtxLeverage.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))]

    async def set_leverage(
        self,
        *,
        contract_code: str,
        lever_rate: int,
        margin_mode: str | None = None,
        position_side: str | None = None,
    ) -> HtxLeverage:
        """设置杠杆。"""
        if lever_rate <= 0:
            raise HtxValidationError("lever_rate 必须大于 0")
        body = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode or self.config.margin_mode,
                "lever_rate": lever_rate,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "POST", "/v5/position/lever", body=body, private=True, kind="trade"
        )
        return HtxLeverage.from_api(as_mapping(payload.get("data")))

    async def get_position_mode(self) -> HtxPositionMode:
        """查询持仓模式。"""
        payload = await self._request_json("GET", "/v5/position/mode", private=True, kind="read")
        return HtxPositionMode.from_api(as_mapping(payload.get("data")))

    async def set_position_mode(self, position_mode: str) -> HtxPositionMode:
        """设置持仓模式。"""
        if position_mode not in {"single_side", "dual_side"}:
            raise HtxValidationError("position_mode 必须是 single_side 或 dual_side")
        payload = await self._request_json(
            "POST",
            "/v5/position/mode",
            body={"position_mode": position_mode},
            private=True,
            kind="trade",
        )
        return HtxPositionMode.from_api(as_mapping(payload.get("data")))

    async def get_risk_limits(
        self,
        *,
        contract_code: str | None = None,
        margin_mode: str | None = None,
        position_side: str | None = None,
    ) -> list[HtxRiskLimit]:
        """查询当前风险限额。"""
        params = _compact(
            {
                "contract_code": contract_code,
                "margin_mode": margin_mode,
                "position_side": position_side,
            }
        )
        payload = await self._request_json(
            "GET", "/v5/position/risk/limit", params=params, private=True, kind="read"
        )
        return [
            HtxRiskLimit.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))
        ]

    async def get_risk_limit_tiers(
        self,
        contract_code: str,
        *,
        margin_mode: str | None = None,
    ) -> list[HtxRiskLimit]:
        """查询风险限额档位。"""
        params = _compact({"contract_code": contract_code, "margin_mode": margin_mode})
        payload = await self._request_json(
            "GET", "/v5/position/risk/limit_tier", params=params, private=True, kind="read"
        )
        return [
            HtxRiskLimit.from_api(as_mapping(item)) for item in as_sequence(payload.get("data"))
        ]

    async def connectivity_test(self) -> HtxConnectivityResult:
        """检查 REST 连通性；配置了凭证时同时检查私有余额接口。"""
        checks: list[HtxEndpointCheck] = []
        server_time: int | None = None
        rest_ok = False

        started = time.perf_counter()
        try:
            server_time = await self.get_server_time()
            rest_ok = server_time > 0
            checks.append(
                HtxEndpointCheck(
                    name="server_time",
                    ok=rest_ok,
                    detail=f"server_time={server_time}",
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            )
        except Exception as exc:
            checks.append(HtxEndpointCheck("server_time", False, str(exc)))

        if self.config.has_credentials:
            started = time.perf_counter()
            try:
                balance = await self.get_balance()
                checks.append(
                    HtxEndpointCheck(
                        name="account_balance",
                        ok=True,
                        detail=f"equity={balance.equity}",
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
                )
            except Exception as exc:
                checks.append(HtxEndpointCheck("account_balance", False, str(exc)))

        return HtxConnectivityResult(
            rest_ok=rest_ok,
            credentials_configured=self.config.has_credentials,
            demo=self.config.demo,
            server_time_ms=server_time,
            checks=tuple(checks),
        )

    async def check_permissions(self) -> HtxPermissionCheck:
        """检查读权限（账户/持仓/订单）；不提交真实订单故交易权限标为未知。"""
        if not self.config.has_credentials:
            return HtxPermissionCheck(
                account_read=False,
                position_read=False,
                order_read=False,
                trade_unknown=True,
                errors=("未配置 HTX API Key/Secret",),
            )
        errors: list[str] = []
        account_read = await self._probe("账户余额", self.get_balance, errors)
        position_read = await self._probe("持仓", self.get_positions, errors)
        order_read = await self._probe("未完成订单", self.get_open_orders, errors)
        return HtxPermissionCheck(
            account_read=account_read,
            position_read=position_read,
            order_read=order_read,
            trade_unknown=True,
            errors=tuple(errors),
        )

    async def _probe(
        self,
        name: str,
        call: Callable[..., Awaitable[object]],
        errors: list[str],
    ) -> bool:
        """执行一次权限探测并收集错误信息。"""
        try:
            await call()
            return True
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            return False


__all__ = [
    "HtxConnectivityResult",
    "HtxEndpointCheck",
    "HtxPermissionCheck",
    "HtxRestAccountMixin",
]

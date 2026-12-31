"""后台服务 HTTP API 客户端。

Desktop 只能通过该客户端访问后台，不直接操作数据库或交易所。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx

from astra_trade.common.contracts.system import BackendActionResponse, BackendStatusDTO
from astra_trade.common.utils.token import TOKEN_HEADER

_STRATEGY_WRITE_TIMEOUT_SECONDS = 15.0
_STRATEGY_ACTION_TIMEOUT_SECONDS = 60.0


class BackendApiClient:
    """同步版后台服务 API 客户端。"""

    def __init__(self, base_url: str, token: str, timeout: float = 3.0) -> None:
        """创建带内部令牌的 HTTP 客户端。

        Args:
            base_url: 后台服务 HTTP 根地址。
            token: 内部访问令牌。
            timeout: 单次请求超时秒数，默认 3 秒。

        Note:
            关闭环境代理继承：访问 127.0.0.1 时如果误走系统代理，
            会表现为 502 / 长时间卡顿。
        """
        self._client = httpx.Client(
            base_url=base_url,
            headers={TOKEN_HEADER: token},
            timeout=timeout,
            trust_env=False,
        )

    def close(self) -> None:
        """关闭底层 HTTP 连接池。"""
        self._client.close()

    def health(self) -> dict[str, Any]:
        """存活探测（无需令牌）。"""
        response = self._client.get("/api/health")
        _ensure_ok(response)
        payload = response.json()
        return payload if isinstance(payload, dict) else {}

    def status(self) -> BackendStatusDTO:
        """获取后台服务及各模块运行时状态。

        Returns:
            当前后台服务状态快照。
        """
        response = self._client.get("/api/status")
        _ensure_ok(response)
        return BackendStatusDTO.model_validate(response.json())

    def start_backend(self) -> BackendActionResponse:
        """启动后台模块运行时与受管任务。"""
        response = self._client.post("/api/backend/start")
        _ensure_ok(response)
        return BackendActionResponse.model_validate(response.json())

    def stop_backend(self) -> BackendActionResponse:
        """停止后台模块运行时与受管任务。"""
        response = self._client.post("/api/backend/stop")
        _ensure_ok(response)
        return BackendActionResponse.model_validate(response.json())

    def restart_backend(self) -> BackendActionResponse:
        """重启后台模块运行时与受管任务。"""
        response = self._client.post("/api/backend/restart")
        _ensure_ok(response)
        return BackendActionResponse.model_validate(response.json())

    def _get_json(self, path: str, *, timeout: float | None = None, **params: Any) -> Any:
        """GET 并返回 JSON。"""
        response = self._client.get(path, params=params or None, timeout=timeout)
        _ensure_ok(response)
        return response.json()

    def _post_json(
        self,
        path: str,
        payload: Any = None,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """POST 并返回 JSON；``timeout`` 用于耗时请求（如模型连通测试）。"""
        response = self._client.post(path, json=payload, params=params or None, timeout=timeout)
        _ensure_ok(response)
        return response.json()

    def _put_json(
        self,
        path: str,
        payload: Any,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """PUT 并返回 JSON；``timeout`` 用于耗时写操作。"""
        response = self._client.put(
            path,
            json=payload,
            params=params or None,
            timeout=timeout,
        )
        _ensure_ok(response)
        return response.json()

    def _delete_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        """DELETE 并返回 JSON。"""
        response = self._client.delete(path, params=params or None)
        _ensure_ok(response)
        return response.json()

    def dashboard(
        self,
        account_id: int | None = None,
        *,
        start_ms: int | None = None,
    ) -> dict[str, Any]:
        """仪表盘聚合数据；指定账户时按该账户聚合。"""
        params = _account(account_id)
        if start_ms is not None:
            params["start_ms"] = start_ms
        payload = self._get_json("/api/dashboard", **params)
        return payload if isinstance(payload, dict) else {}

    def account(self, account_id: int | None = None) -> dict[str, Any]:
        """账户快照。"""
        payload = self._get_json("/api/account", **_account(account_id))
        return payload if isinstance(payload, dict) else {}

    def positions(self, account_id: int | None = None) -> list[dict[str, Any]]:
        """当前持仓。"""
        return _as_list(self._get_json("/api/positions", **_account(account_id)))

    def orders(self, limit: int = 200, account_id: int | None = None) -> list[dict[str, Any]]:
        """订单列表。"""
        return _as_list(self._get_json("/api/orders", limit=limit, **_account(account_id)))

    def trade_events(
        self,
        limit: int = 100,
        account_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """交易事件。"""
        return _as_list(self._get_json("/api/events", limit=limit, **_account(account_id)))

    def pnl_analysis(
        self,
        days: int = 30,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """盈亏分析：已实现/未实现盈亏、手续费与胜率。"""
        payload = self._get_json("/api/analysis/pnl", days=days, **_account(account_id))
        return payload if isinstance(payload, dict) else {}

    def cancel_order(
        self,
        local_order_id: str,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """撤单。"""
        result = self._post_json(
            f"/api/orders/{local_order_id}/cancel",
            params=_account(account_id),
        )
        return result if isinstance(result, dict) else {}

    def close_position(
        self,
        payload: dict[str, Any],
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """手动平仓。"""
        result = self._post_json(
            "/api/positions/close",
            payload,
            params=_account(account_id),
        )
        return result if isinstance(result, dict) else {}

    def strategies(self, account_id: int | None = None) -> list[dict[str, Any]]:
        """策略列表。"""
        return _as_list(self._get_json("/api/strategies", **_account(account_id)))

    def strategy_detail(
        self,
        strategy_id: str,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """策略详情。"""
        payload = self._get_json(f"/api/strategies/{strategy_id}", **_account(account_id))
        return payload if isinstance(payload, dict) else {}

    def create_strategy(
        self,
        payload: dict[str, Any],
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """创建策略；策略归属于指定账户。"""
        result = self._post_json(
            "/api/strategies",
            payload,
            params=_account(account_id),
            timeout=_STRATEGY_WRITE_TIMEOUT_SECONDS,
        )
        return result if isinstance(result, dict) else {}

    def update_strategy(
        self,
        strategy_id: str,
        payload: dict[str, Any],
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """编辑未启动策略；策略归属于指定账户。"""
        result = self._put_json(
            f"/api/strategies/{strategy_id}",
            payload,
            params=_account(account_id),
            timeout=_STRATEGY_WRITE_TIMEOUT_SECONDS,
        )
        return result if isinstance(result, dict) else {}

    def strategy_action(
        self,
        strategy_id: str,
        action: str,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """启动/暂停/恢复/停止/平仓策略。"""
        result = self._post_json(
            f"/api/strategies/{strategy_id}/{action}",
            params=_account(account_id),
            timeout=_STRATEGY_ACTION_TIMEOUT_SECONDS,
        )
        return result if isinstance(result, dict) else {}

    def risk_config(self, account_id: int | None = None) -> dict[str, Any]:
        """风控配置。"""
        payload = self._get_json("/api/risk/config", **_account(account_id))
        return payload if isinstance(payload, dict) else {}

    def update_risk_config(
        self,
        payload: dict[str, Any],
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """更新风控配置。"""
        result = self._put_json("/api/risk/config", payload, params=_account(account_id))
        return result if isinstance(result, dict) else {}

    def save_risk_override(
        self,
        symbol: str,
        payload: dict[str, Any],
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """保存币种风控覆盖；字段为空即继承账户默认。"""
        result = self._put_json(
            f"/api/risk/overrides/{symbol}", payload, params=_account(account_id)
        )
        return result if isinstance(result, dict) else {}

    def delete_risk_override(self, symbol: str, account_id: int | None = None) -> dict[str, Any]:
        """删除币种风控覆盖，回到账户默认。"""
        result = self._delete_json(f"/api/risk/overrides/{symbol}", params=_account(account_id))
        return result if isinstance(result, dict) else {}

    def kill_switch(
        self,
        enabled: bool,
        reason: str = "ui",
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """停止/恢复新开仓。"""
        result = self._post_json(
            "/api/risk/kill-switch",
            {"enabled": enabled, "reason": reason},
            params=_account(account_id),
        )
        return result if isinstance(result, dict) else {}

    def risk_records(
        self,
        limit: int = 200,
        account_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """风控记录。"""
        return _as_list(self._get_json("/api/risk/records", limit=limit, **_account(account_id)))

    def trading_profiles(self, account_id: int | None = None) -> dict[str, Any]:
        """查询全部统一交易方案及当前账户匹配状态。"""
        payload = self._get_json("/api/trading-profiles", **_account(account_id))
        return payload if isinstance(payload, dict) else {"items": [], "matched_profile_id": None}

    def create_trading_profile(
        self,
        payload: dict[str, Any],
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """创建自定义交易方案。"""
        result = self._post_json("/api/trading-profiles", payload, params=_account(account_id))
        return result if isinstance(result, dict) else {}

    def update_trading_profile(
        self,
        profile_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """更新交易方案（支持修改内置或自定义方案）。"""
        result = self._put_json(f"/api/trading-profiles/{profile_id}", payload)
        return result if isinstance(result, dict) else {}

    def reset_trading_profile(self, profile_id: str) -> dict[str, Any]:
        """恢复内置交易方案为出厂默认。"""
        result = self._post_json(f"/api/trading-profiles/{profile_id}/reset", {})
        return result if isinstance(result, dict) else {}

    def delete_trading_profile(self, profile_id: str) -> dict[str, Any]:
        """删除自定义交易方案。"""
        result = self._delete_json(f"/api/trading-profiles/{profile_id}")
        return result if isinstance(result, dict) else {}

    def apply_trading_profile(
        self,
        profile_id: str,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """一键联动应用交易方案到当前账户的信号配置与风控配置。"""
        result = self._post_json(
            f"/api/trading-profiles/{profile_id}/apply",
            {},
            params=_account(account_id),
        )
        return result if isinstance(result, dict) else {}

    def market(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 200,
        *,
        timeout: float | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """行情与 K 线。"""
        payload = self._get_json(
            f"/api/market/{symbol}",
            timeframe=timeframe,
            limit=limit,
            timeout=timeout,
            **_account(account_id),
        )
        return payload if isinstance(payload, dict) else {}

    def contract_info(
        self,
        symbol: str,
        *,
        timeout: float | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """读取交易所合约规格。"""
        payload = self._get_json(
            f"/api/market/{symbol}/contract",
            timeout=timeout,
            **_account(account_id),
        )
        return payload if isinstance(payload, dict) else {}

    def market_tickers(
        self,
        symbols: Sequence[str],
        *,
        timeout: float | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """批量行情快照。

        Args:
            symbols: 合约代码列表。
            timeout: 本次请求超时秒数。
            account_id: 账户主键；为空时使用主账户行情。
        """
        payload = self._get_json(
            "/api/market/tickers",
            symbols=",".join(symbols),
            timeout=timeout,
            **_account(account_id),
        )
        return payload if isinstance(payload, dict) else {}

    def agent_status(self) -> dict[str, Any]:
        """Agent 状态。"""
        payload = self._get_json("/api/agent/status")
        return payload if isinstance(payload, dict) else {}

    def agent_decisions(
        self,
        *,
        limit: int | None = None,
        before_ms: int | None = None,
        before_id: int | None = None,
        since_ms: int | None = None,
        symbol: str | None = None,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        """AI 决策记录（支持游标分页与筛选）。"""
        params: dict[str, Any] = {}
        if limit is not None:
            params["limit"] = limit
        if before_ms is not None:
            params["before_ms"] = before_ms
        if before_id is not None:
            params["before_id"] = before_id
        if since_ms is not None:
            params["since_ms"] = since_ms
        if symbol:
            params["symbol"] = symbol
        if action:
            params["action"] = action
        return _as_list(self._get_json("/api/agent/decisions", **params))

    def agent_executions(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        """Agent 运行记录（含失败轮次，用于决策流展示）。"""
        params: dict[str, Any] = {}
        if limit is not None:
            params["limit"] = limit
        return _as_list(self._get_json("/api/agent/executions", **params))

    def agent_tool_calls(
        self,
        *,
        limit: int | None = None,
        execution_ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """工具调用记录（支持按运行 ID 批量筛选）。"""
        params: dict[str, Any] = {}
        if limit is not None:
            params["limit"] = limit
        if execution_ids is not None:
            cleaned = [str(item).strip() for item in execution_ids if str(item).strip()]
            if not cleaned:
                return []
            params["execution_ids"] = ",".join(cleaned)
        return _as_list(self._get_json("/api/agent/tool-calls", **params))

    def run_agent(self) -> dict[str, Any]:
        """手动触发 Agent。

        一轮分析可能包含多个币种子运行，耗时明显长于普通接口，
        超时放宽到 300 秒，避免界面误报 ReadTimeout。
        """
        result = self._post_json("/api/agent/run", timeout=300.0)
        return result if isinstance(result, dict) else {}

    def exchange_status(self) -> dict[str, Any]:
        """交易所配置摘要。"""
        payload = self._get_json("/api/exchange/status")
        return payload if isinstance(payload, dict) else {}

    def test_exchange(self, account_id: int | None = None) -> dict[str, Any]:
        """测试指定账户的交易所连接。"""
        result = self._post_json("/api/exchange/test", params=_account(account_id))
        return result if isinstance(result, dict) else {}

    def system_info(self) -> dict[str, Any]:
        """系统信息（含各进程常驻内存与库大小）。"""
        payload = self._get_json("/api/system/info")
        return payload if isinstance(payload, dict) else {}

    def cleanup_memory(self, deep: bool = False) -> dict[str, Any]:
        """清理各进程的内存残留，返回释放量与清理前后快照。

        Worker 需要遍历并重建行情状态表，耗时比普通接口长，超时放宽到 30 秒。

        Args:
            deep: 是否连仍在订阅的行情快照一起清空（会导致界面短暂空白）。
        """
        result = self._post_json(
            "/api/system/cleanup",
            {"scope": "memory", "deep": bool(deep)},
            timeout=30.0,
        )
        return result if isinstance(result, dict) else {}

    def prune_market_klines(self, keep_days: int = 90) -> dict[str, Any]:
        """删除超过保留期的已收盘 K 线，返回删除行数与库大小。

        删除可能涉及数十万行，分批提交耗时较长，超时放宽到 120 秒。

        Args:
            keep_days: 保留最近多少天的 K 线。
        """
        result = self._post_json(
            "/api/system/cleanup",
            {"scope": "market_history", "keep_days": int(keep_days)},
            timeout=120.0,
        )
        return result if isinstance(result, dict) else {}

    def ui_settings(self) -> dict[str, Any]:
        """读取 UI 设置（主题等）。"""
        payload = self._get_json("/api/ui/settings")
        return payload if isinstance(payload, dict) else {}

    def update_ui_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """更新 UI 设置。"""
        result = self._put_json("/api/ui/settings", payload)
        return result if isinstance(result, dict) else {}

    def ai_providers(self) -> list[dict[str, Any]]:
        """列出模型供应商。"""
        return _as_list(self._get_json("/api/ai/providers"))

    def save_ai_provider(self, payload: dict[str, Any]) -> dict[str, Any]:
        """创建或更新模型供应商。"""
        result = self._post_json("/api/ai/providers", payload)
        return result if isinstance(result, dict) else {}

    def update_ai_provider(self, provider_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """更新指定模型供应商。"""
        result = self._put_json(f"/api/ai/providers/{provider_id}", payload)
        return result if isinstance(result, dict) else {}

    def delete_ai_provider(self, provider_id: str) -> dict[str, Any]:
        """删除模型供应商。"""
        result = self._delete_json(f"/api/ai/providers/{provider_id}")
        return result if isinstance(result, dict) else {}

    def ai_models(self, provider_id: str | None = None) -> list[dict[str, Any]]:
        """列出模型；可按供应商过滤。"""
        params: dict[str, Any] = {}
        if provider_id:
            params["provider_id"] = provider_id
        return _as_list(self._get_json("/api/ai/models", **params))

    def save_ai_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        """创建或更新模型。"""
        result = self._post_json("/api/ai/models", payload)
        return result if isinstance(result, dict) else {}

    def update_ai_model(self, model_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """更新指定模型。"""
        result = self._put_json(f"/api/ai/models/{model_id}", payload)
        return result if isinstance(result, dict) else {}

    def set_default_ai_model(self, model_id: str) -> dict[str, Any]:
        """设置默认模型。"""
        result = self._post_json(f"/api/ai/models/{model_id}/default")
        return result if isinstance(result, dict) else {}

    def test_ai_model(self, model_id: str) -> dict[str, Any]:
        """用该模型发一次最小请求，验证供应商与模型组合是否可用。

        真实大模型请求可能耗时数秒，超时放宽到 60 秒（默认 3 秒不够）。
        """
        result = self._post_json(f"/api/ai/models/{model_id}/test", timeout=60.0)
        return result if isinstance(result, dict) else {}

    def test_ai_provider(self, provider_id: str) -> dict[str, Any]:
        """逐个模型测试该供应商，返回总数/通过数与汇总文案。

        多个模型是串行请求，超时按模型数放宽到 180 秒，避免误报超时。
        """
        result = self._post_json(f"/api/ai/providers/{provider_id}/test", timeout=180.0)
        return result if isinstance(result, dict) else {}

    def delete_ai_model(self, model_id: str) -> dict[str, Any]:
        """删除模型。"""
        result = self._delete_json(f"/api/ai/models/{model_id}")
        return result if isinstance(result, dict) else {}

    def ai_token_stats(self) -> dict[str, Any]:
        """Token 总计、模型、日、月统计。"""
        payload = self._get_json("/api/ai/token-stats")
        return payload if isinstance(payload, dict) else {}

    def ai_logs(
        self,
        model_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """查询全局或按模型筛选的逐次调用日志。"""
        params: dict[str, Any] = {"limit": limit}
        if model_id:
            params["model_id"] = model_id
        return _as_list(self._get_json("/api/ai/logs", **params))

    def ai_model_logs(self, model_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """模型逐次调用日志。"""
        return _as_list(self._get_json(f"/api/ai/models/{model_id}/logs", limit=limit))

    def ai_tasks(self) -> list[dict[str, Any]]:
        """列出任务清单及其绑定模型。"""
        return _as_list(self._get_json("/api/ai/tasks"))

    def bind_ai_task(self, task: str, model_id: str | None) -> dict[str, Any]:
        """绑定任务到模型；``model_id`` 为空时解除绑定。"""
        result = self._put_json(f"/api/ai/tasks/{task}", {"model_id": model_id})
        return result if isinstance(result, dict) else {}

    def agent_config(self) -> dict[str, Any]:
        """读取 Agent 配置。"""
        payload = self._get_json("/api/ai/config")
        return payload if isinstance(payload, dict) else {}

    def update_agent_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        """更新 Agent 配置。"""
        result = self._put_json("/api/ai/config", payload)
        return result if isinstance(result, dict) else {}

    def signals(
        self,
        *,
        symbol: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """列出波段/多周期机会信号流水。"""
        params: dict[str, Any] = {"limit": limit}
        if symbol:
            params["symbol"] = symbol
        if status:
            params["status"] = status
        return _as_list(self._get_json("/api/agent/signals", **params))

    def signal_detail(self, signal_id: str) -> dict[str, Any]:
        """读取单条信号详情（含 12 项闸门与结果追踪）。"""
        payload = self._get_json(f"/api/agent/signals/{signal_id}")
        return payload if isinstance(payload, dict) else {}

    def signals_performance(self, *, horizon: str = "24h") -> dict[str, Any]:
        """读取信号按形态与否决归因的统计汇总。"""
        payload = self._get_json("/api/agent/signals/performance", horizon=horizon)
        return payload if isinstance(payload, dict) else {}

    def scan_signals(self, symbols: Sequence[str] | None = None) -> dict[str, Any]:
        """手动立即触发一次确定性机会扫描。"""
        body: dict[str, Any] = {}
        if symbols is not None:
            cleaned = [str(item).strip() for item in symbols if str(item).strip()]
            if cleaned:
                body["symbols"] = cleaned
        result = self._post_json("/api/agent/signals/scan", body, timeout=120.0)
        return result if isinstance(result, dict) else {}

    def setup_config(
        self,
        *,
        exchange_id: int | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """读取机会引擎模式与扫盘周期预设配置。"""
        params: dict[str, Any] = {}
        if exchange_id and exchange_id > 0:
            params["exchange_id"] = int(exchange_id)
        if account_id and account_id > 0:
            params["account_id"] = int(account_id)
        payload = self._get_json("/api/agent/setup-config", **params)
        return payload if isinstance(payload, dict) else {}

    def update_setup_config(
        self,
        payload: dict[str, Any],
        *,
        exchange_id: int | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """更新机会引擎模式与扫盘周期预设配置。"""
        params: dict[str, Any] = {}
        if exchange_id and exchange_id > 0:
            params["exchange_id"] = int(exchange_id)
        if account_id and account_id > 0:
            params["account_id"] = int(account_id)
        result = self._put_json("/api/agent/setup-config", payload, params=params or None)
        return result if isinstance(result, dict) else {}

    def gates(
        self,
        *,
        exchange_id: int | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """读取按重要程度排序（#1..#13）的独立入场闸门配置列表。"""
        params: dict[str, Any] = {}
        if exchange_id and exchange_id > 0:
            params["exchange_id"] = int(exchange_id)
        if account_id and account_id > 0:
            params["account_id"] = int(account_id)
        payload = self._get_json("/api/agent/gates", **params)
        return payload if isinstance(payload, dict) else {}

    def update_gate(
        self,
        gate_code: str,
        payload: dict[str, Any],
        *,
        exchange_id: int | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """更新单条闸门的启停、排序或私有参数（禁止包含公共全局参数）。"""
        params: dict[str, Any] = {}
        if exchange_id and exchange_id > 0:
            params["exchange_id"] = int(exchange_id)
        if account_id and account_id > 0:
            params["account_id"] = int(account_id)
        result = self._put_json(f"/api/agent/gates/{gate_code}", payload, params=params or None)
        return result if isinstance(result, dict) else {}

    def reset_gate(
        self,
        gate_code: str,
        *,
        exchange_id: int | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """将单条闸门恢复为出厂默认值。"""
        params: dict[str, Any] = {}
        if exchange_id and exchange_id > 0:
            params["exchange_id"] = int(exchange_id)
        if account_id and account_id > 0:
            params["account_id"] = int(account_id)
        result = self._post_json(f"/api/agent/gates/{gate_code}/reset", {}, params=params or None)
        return result if isinstance(result, dict) else {}

    def report_variables(self) -> list[dict[str, Any]]:
        """列出报告提示词支持的全部可插入参数元数据。"""
        return _as_list(self._get_json("/api/reports/variables"))

    def report_tasks(self) -> list[dict[str, Any]]:
        """列出全部定时报告任务。"""
        return _as_list(self._get_json("/api/reports/tasks"))

    def create_report_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        """创建定时报告任务。"""
        result = self._post_json("/api/reports/tasks", payload)
        return result if isinstance(result, dict) else {}

    def update_report_task(self, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """更新定时报告任务。"""
        result = self._put_json(f"/api/reports/tasks/{task_id}", payload)
        return result if isinstance(result, dict) else {}

    def delete_report_task(self, task_id: str) -> dict[str, Any]:
        """删除定时报告任务。"""
        result = self._delete_json(f"/api/reports/tasks/{task_id}")
        return result if isinstance(result, dict) else {}

    def run_report_task(self, task_id: str) -> dict[str, Any]:
        """立即手动执行一次定时报告任务（放宽超时以匹配后台 LLM 解读）。"""
        result = self._post_json(f"/api/reports/tasks/{task_id}/run", {}, timeout=150.0)
        return result if isinstance(result, dict) else {}

    def report_runs(
        self,
        *,
        task_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """查询报告执行历史（可按任务筛选）。"""
        params: dict[str, Any] = {"limit": int(limit)}
        if task_id:
            params["task_id"] = task_id
        return _as_list(self._get_json("/api/reports/runs", **params))

    def decide_report_proposal(
        self,
        run_id: str,
        proposal_id: str,
        *,
        action: str,
        exchange_id: int | None = None,
        target_account_id: int | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """人工确认应用或拒绝单条报告提案。"""
        body: dict[str, Any] = {"action": action, "reason": reason}
        if exchange_id is not None and exchange_id > 0:
            body["exchange_id"] = int(exchange_id)
        if target_account_id is not None and target_account_id > 0:
            body["target_account_id"] = int(target_account_id)
        result = self._post_json(
            f"/api/reports/runs/{run_id}/proposals/{proposal_id}/decision",
            body,
        )
        return result if isinstance(result, dict) else {}

    def rollback_report_proposal(self, run_id: str, proposal_id: str) -> dict[str, Any]:
        """一键回滚已应用的报告提案。"""
        result = self._post_json(
            f"/api/reports/runs/{run_id}/proposals/{proposal_id}/rollback",
            {},
        )
        return result if isinstance(result, dict) else {}

    def exchanges(self) -> list[dict[str, Any]]:
        """列出交易所对接。"""
        return _as_list(self._get_json("/api/exchanges"))

    def save_exchange(self, payload: dict[str, Any]) -> dict[str, Any]:
        """创建或更新交易所对接。"""
        result = self._post_json("/api/exchanges", payload)
        return result if isinstance(result, dict) else {}

    def set_default_exchange(self, exchange_id: int) -> dict[str, Any]:
        """设置默认交易所对接。"""
        result = self._post_json(f"/api/exchanges/{exchange_id}/default")
        return result if isinstance(result, dict) else {}

    def delete_exchange(self, exchange_id: int) -> dict[str, Any]:
        """删除交易所对接。"""
        result = self._delete_json(f"/api/exchanges/{exchange_id}")
        return result if isinstance(result, dict) else {}

    def exchange_accounts(self, exchange_id: int | None = None) -> list[dict[str, Any]]:
        """列出交易所账户。"""
        params: dict[str, Any] = {}
        if exchange_id is not None:
            params["exchange_id"] = exchange_id
        return _as_list(self._get_json("/api/exchange-accounts", **params))

    def save_exchange_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        """创建或更新交易所账户。"""
        result = self._post_json("/api/exchange-accounts", payload)
        return result if isinstance(result, dict) else {}

    def set_default_exchange_account(self, account_id: int) -> dict[str, Any]:
        """设置交易所内默认账户。"""
        result = self._post_json(f"/api/exchange-accounts/{account_id}/default")
        return result if isinstance(result, dict) else {}

    def delete_exchange_account(self, account_id: int) -> dict[str, Any]:
        """删除交易所账户。"""
        result = self._delete_json(f"/api/exchange-accounts/{account_id}")
        return result if isinstance(result, dict) else {}

    def deposit_demo_funds(self, account_id: int, amount: float | str) -> dict[str, Any]:
        """给模拟交易所的账户充入虚拟资金，返回更新后的账户。"""
        result = self._post_json(
            f"/api/exchange-accounts/{account_id}/deposit", {"amount": str(amount)}
        )
        return result if isinstance(result, dict) else {}

    def exchange_cash_flows(self, account_id: int, limit: int = 200) -> list[dict[str, Any]]:
        """列出账户的资金流水（充入 / 划出），按时间倒序。"""
        return _as_list(
            self._get_json(f"/api/exchange-accounts/{account_id}/cash-flows", limit=limit)
        )

    def exchange_leverages(self, account_id: int, refresh: bool = False) -> dict[str, Any]:
        """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
        payload = self._get_json(
            f"/api/exchange-accounts/{account_id}/leverages",
            refresh=refresh,
            timeout=30.0,
        )
        return payload if isinstance(payload, dict) else {}

    def save_exchange_leverages(
        self, account_id: int, items: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """保存期望杠杆；只落库，不下发交易所。"""
        result = self._put_json(
            f"/api/exchange-accounts/{account_id}/leverages",
            {"items": items},
            timeout=30.0,
        )
        return result if isinstance(result, dict) else {}

    def sync_exchange_leverages(
        self,
        account_id: int,
        items: list[dict[str, Any]],
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        """保存并下发杠杆；逐合约返回结果，超时放宽。"""
        result = self._post_json(
            f"/api/exchange-accounts/{account_id}/leverages/sync",
            {"items": items, "force": force},
            timeout=60.0,
        )
        return result if isinstance(result, dict) else {}

    def selectable_accounts(self) -> list[dict[str, Any]]:
        """顶部栏可切换的账户列表。"""
        return _as_list(self._get_json("/api/accounts/selectable"))

    def switch_account(self, account_id: int) -> dict[str, Any]:
        """切换全局默认账户。"""
        result = self._post_json("/api/accounts/switch", {"account_id": account_id})
        return result if isinstance(result, dict) else {}

    def accounts(self) -> list[dict[str, Any]]:
        """已加载账户。"""
        return _as_list(self._get_json("/api/accounts"))

    def shutdown(self) -> dict[str, Any]:
        """停止后台服务并退出后台进程。"""
        payload = self._post_json("/api/shutdown")
        return payload if isinstance(payload, dict) else {}

    # ---------- 提示词管理、动态工具与舆情看盘接口 ----------

    def agent_prompts(self) -> list[dict[str, Any]]:
        """获取全部内置提示词片段及用户覆盖状态。"""
        return _as_list(self._get_json("/api/agent/prompts"))

    def save_agent_prompt(self, key: str, content: str, *, mode: str = "replace") -> dict[str, Any]:
        """保存自定义提示词覆盖。"""
        payload = self._put_json(f"/api/agent/prompts/{key}", {"content": content, "mode": mode})
        return payload if isinstance(payload, dict) else {}

    def reset_agent_prompt(self, key: str) -> dict[str, Any]:
        """恢复提示词片段为内置默认。"""
        payload = self._delete_json(f"/api/agent/prompts/{key}")
        return payload if isinstance(payload, dict) else {}

    def preview_agent_prompts(
        self,
        *,
        target: str = "agent.decision",
        reason: str = "scheduled",
        trade_mode: str = "AUTO",
        present_sections: list[str] | None = None,
    ) -> dict[str, Any]:
        """按指定场景预览组合后的完整提示词。"""
        payload = self._post_json(
            "/api/agent/prompts/preview",
            {
                "target": target,
                "reason": reason,
                "trade_mode": trade_mode,
                "present_sections": present_sections or [],
            },
        )
        return payload if isinstance(payload, dict) else {}

    def agent_tools(self) -> dict[str, Any]:
        """动态获取各后台服务上报的工具清单。"""
        payload = self._get_json("/api/agent/tools")
        return payload if isinstance(payload, dict) else {}

    def intel_sources(self) -> list[dict[str, Any]]:
        """获取舆情数据源配置列表。"""
        return _as_list(self._get_json("/api/intel/sources"))

    def save_intel_source(self, source_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """保存舆情数据源配置。"""
        res = self._put_json(f"/api/intel/sources/{source_id}", payload)
        return res if isinstance(res, dict) else {}

    def intel_snapshot(self, symbols: str = "BTC-USDT") -> dict[str, Any]:
        """读取币种舆情聚合快照。"""
        payload = self._get_json("/api/intel/snapshot", symbols=symbols)
        return payload if isinstance(payload, dict) else {"available": False, "items": {}}

    def intel_news(
        self,
        *,
        symbol: str | None = None,
        since_hours: int = 24,
        min_importance: int = 0,
        limit: int = 30,
    ) -> dict[str, Any]:
        """查询轻量新闻摘要列表。"""
        params: dict[str, Any] = {
            "since_hours": since_hours,
            "min_importance": min_importance,
            "limit": limit,
        }
        if symbol:
            params["symbol"] = symbol
        payload = self._get_json("/api/intel/news", **params)
        return payload if isinstance(payload, dict) else {"available": False, "items": []}

    def intel_news_detail(self, item_id: str) -> dict[str, Any]:
        """查询单条新闻详情（含 3 天内完整原文）。"""
        payload = self._get_json(f"/api/intel/news/{item_id}")
        return payload if isinstance(payload, dict) else {}

    def intel_history(
        self, symbol: str = "MARKET", metric: str = "fng", window: str = "7d"
    ) -> dict[str, Any]:
        """查询第三方情绪指标序列。"""
        payload = self._get_json("/api/intel/history", symbol=symbol, metric=metric, window=window)
        return payload if isinstance(payload, dict) else {"available": False, "items": []}

    def skills(self) -> list[dict[str, Any]]:
        """获取已安装的 Skill 包列表（复用共享连接池）。"""
        return _as_list(self._get_json("/api/skills"))

    def tool_sources(self) -> list[dict[str, Any]]:
        """获取工具源/MCP 列表（复用共享连接池）。"""
        return _as_list(self._get_json("/api/tool-sources"))

    def chat_settings(self) -> dict[str, Any]:
        """获取对话全局设置（复用共享连接池）。"""
        payload = self._get_json("/api/chat/settings")
        return payload if isinstance(payload, dict) else {}

    def chat_memories(self) -> list[dict[str, Any]]:
        """获取长期记忆列表（复用共享连接池）。"""
        return _as_list(self._get_json("/api/chat/memories"))

    def market_derivatives(
        self,
        symbol: str = "BTC-USDT",
        *,
        metric: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """查询 Worker 采集的衍生品情绪指标汇总与曲线。"""
        params: dict[str, Any] = {"symbol": symbol, "limit": limit}
        if metric:
            params["metric"] = metric
        payload = self._get_json("/api/market/derivatives", **params)
        return payload if isinstance(payload, dict) else {}


def _account(account_id: int | None) -> dict[str, Any]:
    """构造账户查询参数；未选账户时不附加，保持旧行为。"""
    if not account_id:
        return {}
    return {"account_id": int(account_id)}


def _as_list(value: Any) -> list[dict[str, Any]]:
    """把 JSON 数组转换为字典列表。"""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _error_detail(response: httpx.Response) -> str | None:
    """从错误响应体中提取后端返回的原因。

    Args:
        response: 失败响应。

    Returns:
        可读的失败原因；响应体不含 ``detail`` 时返回 ``None``。
    """
    try:
        payload = response.json()
    except ValueError:
        text = response.text.strip()
        return text[:500] or None
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()[:500]
        if detail is not None:
            return str(detail)[:500]
    return None


def _ensure_ok(response: httpx.Response) -> None:
    """校验响应状态，失败时抛出包含后端原因的状态异常。

    ``httpx`` 默认只给出 ``503 Service Unavailable`` 这类状态行，
    真正的原因藏在响应体的 ``detail`` 里；这里把它拼进异常消息，
    界面弹窗才能直接显示可读信息。
    """
    if response.is_success:
        return
    detail = _error_detail(response)
    if not detail:
        response.raise_for_status()
        return
    raise httpx.HTTPStatusError(
        f"{response.status_code} {response.reason_phrase}: {detail}",
        request=response.request,
        response=response,
    )

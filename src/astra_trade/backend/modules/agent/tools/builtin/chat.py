"""对话助手专用内置工具（仅对 ``chat`` 消费方开放，不暴露给 ``auto``）。

包含：
- ``fetch_url``：带 SSRF / DNS 重绑定防护的网页抓取；
- ``search_web``：默认复用 ``intel`` 新闻检索能力；
- ``read_document`` / ``search_document``：读取与检索会话附件（FTS5）；
- ``export_table``：从数据集句柄或行列表直接导出 CSV / XLSX / Markdown（不经模型搬运）；
- ``query_dataset``：白名单查询本地 JSONL 数据集句柄。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.agent.chat.common.datasets import query_dataset_jsonl
from astra_trade.backend.modules.agent.chat.common.exports import (
    export_report as _export_report_file,
)
from astra_trade.backend.modules.agent.chat.common.exports import (
    export_tabular,
    iter_jsonl_rows,
    redact_for_chat,
    render_svg_bar_chart,
    render_svg_line_chart,
)
from astra_trade.backend.modules.agent.tools.adapters.web import fetch_web_page
from astra_trade.backend.modules.agent.tools.common import (
    SsrfBlockedError,
    ToolDefinition,
    ToolError,
    ToolRegistry,
)

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.service import IntelRuntime


@dataclass(frozen=True, slots=True)
class ChatToolDeps:
    """对话专用工具运行时依赖回调。"""

    exports_dir: Path
    datasets_dir: Path
    session_id_provider: Callable[[], str] = lambda: ""
    read_attachment_chunks: Callable[[str, int, int], Awaitable[list[dict[str, Any]]]] | None = None
    search_attachment_chunks: (
        Callable[[str, str, str | None, int], Awaitable[list[dict[str, Any]]]] | None
    ) = None
    resolve_dataset_path: Callable[[str], Awaitable[Path | None]] | None = None
    record_export: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None
    intel_runtime: IntelRuntime | None = None
    run_in_pool: Callable[..., Awaitable[Any]] | None = None
    list_fills: Callable[[str, int, int], Awaitable[dict[str, Any]]] | None = None
    get_strategy_history: Callable[[str, int], Awaitable[dict[str, Any]]] | None = None
    list_agent_decisions: Callable[[str, str, int], Awaitable[dict[str, Any]]] | None = None
    list_signals: Callable[[str, str, str, bool, int, int], Awaitable[dict[str, Any]]] | None = None
    get_agent_config_safe: Callable[[], Awaitable[dict[str, Any]]] | None = None
    update_setting: Callable[[str, Any, str], Awaitable[dict[str, Any]]] | None = None
    list_trading_profiles: Callable[[], Awaitable[dict[str, Any]]] | None = None
    apply_trading_profile: Callable[[str, str], Awaitable[dict[str, Any]]] | None = None
    mask_amounts_provider: Callable[[], bool] = lambda: False


def build_chat_tools(deps: ChatToolDeps) -> ToolRegistry:
    """构建仅对 ``chat`` 消费方可见的只读/导出工具集。"""
    registry = ToolRegistry()

    async def _offload(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if deps.run_in_pool is not None:
            return await deps.run_in_pool(func, *args, **kwargs)
        return await asyncio.to_thread(func, *args, **kwargs)

    async def fetch_url(args: Mapping[str, Any]) -> dict[str, Any]:
        url = str(args.get("url") or "").strip()
        if not url:
            raise ToolError("缺少 url 参数")
        try:
            return await fetch_web_page(url)
        except SsrfBlockedError as exc:
            raise ToolError(f"SSRF 安全拦截: {exc}") from exc
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    async def search_web(args: Mapping[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ToolError("缺少 query 参数")
        intel = deps.intel_runtime
        if intel is None:
            return {
                "items": [],
                "message": "未启用舆情检索服务，暂不支持在线搜索",
                "untrusted": True,
            }
        since_hours = max(1, min(int(args.get("since_hours") or 24), 168))
        limit = max(1, min(int(args.get("limit") or 8), 10))
        res = await intel.search_news(query, since_hours=since_hours, limit=limit)
        return {**res, "untrusted": True, "source": "web_search"}

    async def read_document(args: Mapping[str, Any]) -> dict[str, Any]:
        attachment_id = str(args.get("attachment_id") or "").strip()
        if not attachment_id:
            raise ToolError("缺少 attachment_id 参数")
        if deps.read_attachment_chunks is None:
            raise ToolError("附件读取服务未就绪")
        offset = max(0, int(args.get("offset") or 0))
        limit = max(1, min(int(args.get("limit") or 5), 20))
        chunks = await deps.read_attachment_chunks(attachment_id, offset, limit)
        return {
            "attachment_id": attachment_id,
            "chunks": chunks,
            "untrusted": True,
            "source": "document",
        }

    async def search_document(args: Mapping[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ToolError("缺少 query 参数")
        if deps.search_attachment_chunks is None:
            raise ToolError("附件检索服务未就绪")
        session_id = str(args.get("session_id") or deps.session_id_provider() or "").strip()
        attachment_id = str(args.get("attachment_id") or "").strip() or None
        limit = max(1, min(int(args.get("limit") or 6), 20))
        hits = await deps.search_attachment_chunks(session_id, query, attachment_id, limit)
        return {
            "query": query,
            "hits": hits,
            "untrusted": True,
            "source": "document",
        }

    async def query_dataset(args: Mapping[str, Any]) -> dict[str, Any]:
        dataset_id = str(args.get("dataset_id") or "").strip()
        if not dataset_id:
            raise ToolError("缺少 dataset_id 参数")
        path: Path | None = None
        if deps.resolve_dataset_path is not None:
            path = await deps.resolve_dataset_path(dataset_id)
        if path is None:
            candidate = deps.datasets_dir / f"{dataset_id}.jsonl"
            if candidate.exists():
                path = candidate
        if path is None:
            raise ToolError(f"数据集不存在: {dataset_id}")
        filters = args.get("filters") if isinstance(args.get("filters"), Mapping) else None
        raw_fields = args.get("fields")
        fields = [str(f) for f in raw_fields] if isinstance(raw_fields, list) else None
        sort_by = str(args["sort_by"]) if args.get("sort_by") else None
        res = await _offload(
            query_dataset_jsonl,
            path,
            filters=filters,
            fields=fields,
            sort_by=sort_by,
            descending=bool(args.get("descending", False)),
            offset=int(args.get("offset") or 0),
            limit=int(args.get("limit") or 50),
        )
        return dict(res) if isinstance(res, Mapping) else {"rows": [], "total": 0}

    async def export_table(args: Mapping[str, Any]) -> dict[str, Any]:
        fmt = str(args.get("format") or "csv").strip().lower()
        title = str(args.get("title") or "导出数据").strip() or "导出数据"
        dataset_id = str(args.get("dataset_id") or "").strip()
        raw_rows = args.get("rows")
        columns_arg = args.get("columns")
        columns = [str(c) for c in columns_arg] if isinstance(columns_arg, list) else None
        redact = bool(args.get("redact", True))

        def _run_export() -> dict[str, Any]:
            if dataset_id:
                ds_path = deps.datasets_dir / f"{dataset_id}.jsonl"
                if not ds_path.exists():
                    raise FileNotFoundError(f"数据集不存在: {dataset_id}")
                rows_iter = iter_jsonl_rows(ds_path)
            elif isinstance(raw_rows, list):
                rows_iter = (dict(r) for r in raw_rows if isinstance(r, Mapping))
            else:
                raise ValueError("必须提供 dataset_id 或 rows")
            res = export_tabular(
                deps.exports_dir,
                rows_iter,
                fmt=fmt,
                title=title,
                columns=columns,
                redact=redact,
            )
            return {
                "export_id": res.export_id,
                "format": res.format,
                "title": res.title,
                "file_path": str(res.file_path),
                "size_bytes": res.size_bytes,
                "row_count": res.row_count,
                "redacted": res.redacted,
            }

        try:
            payload = await _offload(_run_export)
        except (ValueError, FileNotFoundError) as exc:
            raise ToolError(str(exc)) from exc
        if deps.record_export is not None:
            saved = await deps.record_export(
                {**payload, "session_id": str(args.get("session_id") or deps.session_id_provider())}
            )
            if isinstance(saved, Mapping):
                payload = {**payload, **dict(saved)}
        return dict(payload)

    registry.register(
        ToolDefinition(
            "fetch_url",
            "安全抓取公网 HTTP(S) 网页正文（带 SSRF 防护，内容标记为不可信外部数据）。",
            fetch_url,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "search_web",
            "搜索最新加密市场新闻与资讯（复用本地舆情搜索能力）。",
            search_web,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "since_hours": {"type": "integer", "minimum": 1, "maximum": 168},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "read_document",
            "按页/块顺序读取已上传的会话附件内容。",
            read_document,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "attachment_id": {"type": "string"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["attachment_id"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "search_document",
            "使用 FTS5 关键词检索当前会话附件中的相关段落。",
            search_document,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "attachment_id": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["query"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "query_dataset",
            "对本地 JSONL 数据集句柄执行白名单过滤、排序与分页查询（不支持 SQL）。",
            query_dataset,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "filters": {"type": "object"},
                    "fields": {"type": "array", "items": {"type": "string"}},
                    "sort_by": {"type": "string"},
                    "descending": {"type": "boolean"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "required": ["dataset_id"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "export_table",
            "直接将数据集或行数据导出为 CSV / XLSX / Markdown 文件（自动脱敏，不经模型逐行搬运）。",
            export_table,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "format": {"type": "string", "enum": ["csv", "xlsx", "md"]},
                    "title": {"type": "string"},
                    "dataset_id": {"type": "string"},
                    "rows": {"type": "array", "items": {"type": "object"}},
                    "columns": {"type": "array", "items": {"type": "string"}},
                    "redact": {"type": "boolean"},
                },
                "required": ["format"],
            },
        )
    )

    async def export_report(args: Mapping[str, Any]) -> dict[str, Any]:
        fmt = str(args.get("format") or "html").strip().lower()
        template_name = str(args.get("template") or "trade_review").strip()
        title = str(args.get("title") or "").strip()
        summary = str(args.get("summary") or "").strip()
        metrics = args.get("metrics") if isinstance(args.get("metrics"), Mapping) else None
        raw_sections = args.get("sections")
        sections = (
            [dict(s) for s in raw_sections if isinstance(s, Mapping)]
            if isinstance(raw_sections, list)
            else []
        )
        chart_svg = str(args.get("chart_svg") or "")
        custom_html = str(args.get("html") or "")
        custom_markdown = str(args.get("markdown") or "")
        redact = bool(args.get("redact", True))
        try:
            res = await _offload(
                _export_report_file,
                deps.exports_dir,
                fmt=fmt,
                template_name=template_name,
                title=title,
                summary=summary,
                metrics=metrics,
                sections=sections,
                chart_svg=chart_svg,
                html=custom_html,
                markdown=custom_markdown,
                redact=redact,
            )
        except (ValueError, RuntimeError) as exc:
            raise ToolError(str(exc)) from exc
        payload: dict[str, Any] = {
            "export_id": res.export_id,
            "format": res.format,
            "title": res.title,
            "file_path": str(res.file_path),
            "size_bytes": res.size_bytes,
            "row_count": res.row_count,
            "redacted": res.redacted,
        }
        if deps.record_export is not None:
            saved = await deps.record_export(
                {**payload, "session_id": str(args.get("session_id") or deps.session_id_provider())}
            )
            if isinstance(saved, Mapping):
                payload = {**payload, **dict(saved)}
        return dict(payload)

    async def render_chart(args: Mapping[str, Any]) -> dict[str, Any]:
        chart_type = str(args.get("chart_type") or "bar").strip().lower()
        labels = [str(x) for x in (args.get("labels") or [])]
        values = [float(x) for x in (args.get("values") or [])]
        title = str(args.get("title") or "")
        if chart_type == "line":
            svg = render_svg_line_chart(labels, values, title=title)
        else:
            svg = render_svg_bar_chart(labels, values, title=title)
        return {"chart_type": chart_type, "title": title, "svg": svg}

    registry.register(
        ToolDefinition(
            "export_report",
            "导出报告文件（HTML / PDF / DOCX / Markdown）。版式与内容可完全由 AI 自由决定："
            "传入 html（自写 HTML/CSS，适合 html/pdf）或 markdown（适合 md，亦可自动转 html/pdf/docx）；"
            "不传自定义内容时回退到内置模板（trade_review / signal_attribution / risk_check / strategy_brief）。",
            export_report,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "format": {"type": "string", "enum": ["html", "pdf", "docx", "md"]},
                    "template": {
                        "type": "string",
                        "description": "可选内置预设：trade_review / signal_attribution / risk_check / strategy_brief；"
                        "仅决定默认标题与副标题，传入 html 或 markdown 时忽略。",
                    },
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "metrics": {"type": "object"},
                    "sections": {"type": "array", "items": {"type": "object"}},
                    "chart_svg": {"type": "string"},
                    "html": {
                        "type": "string",
                        "description": "自由版式：完整 HTML 文档或 HTML 片段（可含内联 CSS、表格、图表），"
                        "仅 html/pdf 格式生效；无 html 时可与 markdown 二选一。",
                    },
                    "markdown": {
                        "type": "string",
                        "description": "自由内容：完整 Markdown 正文；md 直接写盘，html/pdf 自动渲染，docx 自动转换。",
                    },
                    "redact": {"type": "boolean"},
                },
                "required": ["format"],
            },
        )
    )
    registry.register(
        ToolDefinition(
            "render_chart",
            "渲染轻量 SVG 柱状图或折线图，供对话或 HTML 报告内嵌展示。",
            render_chart,
            enabled_for=("chat",),
            schema={
                "type": "object",
                "properties": {
                    "chart_type": {"type": "string", "enum": ["bar", "line"]},
                    "title": {"type": "string"},
                    "labels": {"type": "array", "items": {"type": "string"}},
                    "values": {"type": "array", "items": {"type": "number"}},
                },
                "required": ["labels", "values"],
            },
        )
    )

    def _apply_redaction(data: dict[str, Any]) -> dict[str, Any]:
        masked = bool(deps.mask_amounts_provider())
        cleaned = redact_for_chat(data, mask_amounts=masked)
        return dict(cleaned) if isinstance(cleaned, Mapping) else data

    if deps.list_fills is not None:
        _fills_fn = deps.list_fills

        async def list_fills(args: Mapping[str, Any]) -> dict[str, Any]:
            sym = str(args.get("symbol") or "").strip().upper()
            since_hours = max(0, int(args.get("since_hours") or 0))
            limit = max(1, min(500, int(args.get("limit") or 100)))
            return _apply_redaction(await _fills_fn(sym, since_hours, limit))

        registry.register(
            ToolDefinition(
                "list_fills",
                "只读查询历史成交流水（trade_fill）与汇总（笔数、胜率、手续费、已实现盈亏、净盈亏）；金额是否脱敏受全局设置控制。",
                list_fills,
                enabled_for=("chat",),
                schema={
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string", "description": "可选，如 BTC-USDT"},
                        "since_hours": {
                            "type": "integer",
                            "description": "可选，仅查最近 N 小时（0 为全历史）",
                        },
                        "limit": {"type": "integer", "default": 100},
                    },
                },
            )
        )

    if deps.get_strategy_history is not None:
        _strat_hist_fn = deps.get_strategy_history

        async def get_strategy_history(args: Mapping[str, Any]) -> dict[str, Any]:
            sid = str(args.get("strategy_id") or "").strip()
            limit = max(1, min(200, int(args.get("limit") or 50)))
            return _apply_redaction(await _strat_hist_fn(sid, limit))

        registry.register(
            ToolDefinition(
                "get_strategy_history",
                "只读查询单策略或全部策略的执行事件明细、last_fill_at 及数据质量指标（孤儿策略数、离场原因/盈亏覆盖率）。",
                get_strategy_history,
                enabled_for=("chat",),
                schema={
                    "type": "object",
                    "properties": {
                        "strategy_id": {
                            "type": "string",
                            "description": "可选；传空返回近期策略汇总与质量指标",
                        },
                        "limit": {"type": "integer", "default": 50},
                    },
                },
            )
        )

    if deps.list_agent_decisions is not None:
        _dec_fn = deps.list_agent_decisions

        async def list_agent_decisions(args: Mapping[str, Any]) -> dict[str, Any]:
            sym = str(args.get("symbol") or "").strip().upper()
            action = str(args.get("action") or "").strip().lower()
            limit = max(1, min(200, int(args.get("limit") or 50)))
            return _apply_redaction(await _dec_fn(sym, action, limit))

        registry.register(
            ToolDefinition(
                "list_agent_decisions",
                "只读查询自动 Agent 决策与运行日志（agent_decision / agent_execution，含每条决策的 execution_status 与 execution_error），用于复盘分析。",
                list_agent_decisions,
                enabled_for=("chat",),
                schema={
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string", "description": "可选，如 BTC-USDT"},
                        "action": {"type": "string", "description": "可选，如 open_direct / hold"},
                        "limit": {"type": "integer", "default": 50},
                    },
                },
            )
        )

    if deps.list_signals is not None:
        _sig_fn = deps.list_signals

        async def list_signals(args: Mapping[str, Any]) -> dict[str, Any]:
            sym = str(args.get("symbol") or "").strip().upper()
            status = str(args.get("status") or "").strip().lower()
            setup_type = str(args.get("setup_type") or "").strip().lower()
            include_outcomes = bool(args.get("include_outcomes", True))
            limit = max(1, min(200, int(args.get("limit") or 50)))
            since_ms = max(0, int(args.get("since_ms") or 0))
            return _apply_redaction(
                await _sig_fn(sym, status, setup_type, include_outcomes, limit, since_ms)
            )

        registry.register(
            ToolDefinition(
                "list_signals",
                "只读查询机会引擎信号记录（含 shadow_logged、candidate、approved、gate_rejected、vetoed、expired、invalidated、pending_entry、filled、closed、reject_stage/reject_reason 及评估结果 signal_outcome）。",
                list_signals,
                enabled_for=("chat",),
                schema={
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string", "description": "可选，如 BTC-USDT"},
                        "status": {
                            "type": "string",
                            "description": "可选，真实状态枚举：shadow_logged / candidate / approved / gate_rejected / vetoed / expired / invalidated / pending_entry / filled / closed / superseded",
                        },
                        "setup_type": {"type": "string", "description": "可选，形态类型过滤"},
                        "include_outcomes": {
                            "type": "boolean",
                            "default": True,
                            "description": "是否附带多周期评估结果（signal_outcome）",
                        },
                        "limit": {"type": "integer", "default": 50},
                        "since_ms": {
                            "type": "integer",
                            "default": 0,
                            "description": "可选，仅返回 created_at_ms >= since_ms 的信号（UTC 毫秒时间戳）",
                        },
                    },
                },
            )
        )
    if deps.get_agent_config_safe is not None:
        _cfg_fn = deps.get_agent_config_safe

        async def get_agent_config_safe(_: Mapping[str, Any]) -> dict[str, Any]:
            return _apply_redaction(await _cfg_fn())

        registry.register(
            ToolDefinition(
                "get_agent_config_safe",
                "只读读取 Agent 调度配置、机会引擎（setup_config）与可用模型参数（强制剔除 API Key、密文与访问令牌）。",
                get_agent_config_safe,
                enabled_for=("chat",),
                schema={"type": "object", "properties": {}},
            )
        )
    if deps.update_setting is not None:
        _upd_fn = deps.update_setting

        async def update_setting(args: Mapping[str, Any]) -> dict[str, Any]:
            key = str(args.get("config_key") or "").strip()
            if not key:
                raise ToolError("config_key 不能为空")
            if "new_value" not in args:
                raise ToolError("new_value 不能为空")
            reason = str(args.get("reason") or "").strip()
            return await _upd_fn(key, args["new_value"], reason)

        registry.register(
            ToolDefinition(
                "update_setting",
                "修改系统配置项（支持 risk.*、agent.*、setup.*、chat.* 非 L4 参数，如 risk.breakeven_trigger_atr、"
                "risk.trailing_stop_atr、agent.max_tool_calls、setup.min_score、setup.min_net_rr、setup.mode、"
                "setup.trend_timeframe、setup.structure_timeframe、setup.trigger_timeframe、setup.signal_valid_bars）；"
                "修改周期时校验 触发 < 结构 ≤ 大势，并自动记忆到对应扫盘周期预设。"
                "询问模式下会生成确认卡片，自动模式下直接生效（强制止损与 API 凭证永远禁止修改）。",
                update_setting,
                risk_level="L2",
                enabled_for=("chat",),
                schema={
                    "type": "object",
                    "properties": {
                        "config_key": {
                            "type": "string",
                            "description": "配置键，如 risk.breakeven_trigger_atr / agent.max_tool_calls / setup.min_score",
                        },
                        "new_value": {
                            "description": "新值（数字、布尔、字符串或列表，需符合配置类型）",
                        },
                        "reason": {
                            "type": "string",
                            "description": "修改原因说明（用于确认卡片与审计日志）",
                        },
                    },
                    "required": ["config_key", "new_value"],
                },
            )
        )
    if deps.list_trading_profiles is not None:
        _list_prof_fn = deps.list_trading_profiles

        async def list_trading_profiles(_: Mapping[str, Any]) -> dict[str, Any]:
            return _apply_redaction(await _list_prof_fn())

        registry.register(
            ToolDefinition(
                "list_trading_profiles",
                "只读查询全部统一交易方案（含可编辑的日内/波段/中长线三层周期、signal_valid_bars、信号参数与风控风格参数）及当前账户匹配的 matched_profile_id。",
                list_trading_profiles,
                enabled_for=("chat",),
                schema={"type": "object", "properties": {}},
            )
        )
    if deps.apply_trading_profile is not None:
        _apply_prof_fn = deps.apply_trading_profile

        async def apply_trading_profile(args: Mapping[str, Any]) -> dict[str, Any]:
            profile_id = str(args.get("profile_id") or "").strip()
            if not profile_id:
                raise ToolError("profile_id 不能为空")
            reason = str(args.get("reason") or "").strip()
            return await _apply_prof_fn(profile_id, reason)

        registry.register(
            ToolDefinition(
                "apply_trading_profile",
                "将指定统一交易方案联动应用到当前账户的信号配置（setup_config）与风控风格参数（risk_config）；"
                "账户安全底线（交易开关、全局停止、强制止损、最大杠杆、总名义额度）永不覆盖；"
                "询问模式下会生成确认卡片，自动模式下直接生效。",
                apply_trading_profile,
                risk_level="L2",
                enabled_for=("chat",),
                schema={
                    "type": "object",
                    "properties": {
                        "profile_id": {
                            "type": "string",
                            "description": "方案 ID，如 builtin_intraday / builtin_swing / builtin_position 或自定义 prof_*",
                        },
                        "reason": {
                            "type": "string",
                            "description": "切换方案原因说明（用于确认卡片与审计日志）",
                        },
                    },
                    "required": ["profile_id"],
                },
            )
        )
    return registry


__all__ = ["ChatToolDeps", "build_chat_tools"]

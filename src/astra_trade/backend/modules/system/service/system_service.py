"""系统配置、清理与内存统计辅助服务。"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any

import structlog

from astra_trade.backend.modules.system.repository import SystemConfigRepository
from astra_trade.common.domain.kline_session import KlineSessionMode, normalize_kline_session_mode

_LAST_CLEANUP_KEY = "system.last_cleanup_ms"
logger = structlog.get_logger(__name__)

# UI 设置字段名与 sys_config 配置键的映射，供变更留痕使用。
_UI_FIELD_TO_CONFIG_KEY: dict[str, str] = {
    "theme": "ui.theme",
    "close_action": "ui.close_action",
    "close_prompt": "ui.close_prompt",
    "tray_notify": "ui.tray_notify",
    "depth_color": "ui.depth_color",
    "kline_session_mode": "market.kline_session_mode",
    "sidebar_collapsed": "ui.sidebar_collapsed",
    "market_side_collapsed": "ui.market_side_collapsed",
}


def _system_config_repository() -> SystemConfigRepository:
    """延迟创建系统配置仓储，避免测试启动即连接数据库。"""
    return SystemConfigRepository.default()


def system_config_repository(
    session_factory: Any | None = None,
) -> SystemConfigRepository:
    """返回绑定指定会话工厂的系统配置仓储。

    供其他模块通过 ``system.service`` 门面读取系统配置，避免直挖 ``repository/``。

    Args:
        session_factory: 可选会话工厂；省略时使用进程级主库会话工厂。

    Returns:
        系统配置仓储实例。
    """
    if session_factory is not None:
        return SystemConfigRepository(session_factory)
    return _system_config_repository()


def _file_size(path: Any) -> int:
    """读取文件字节数；文件不存在或无权限时返回 0。"""
    try:
        return path.stat().st_size if path.exists() else 0
    except OSError:
        return 0


def file_size(path: Any) -> int:
    """公开文件尺寸读取入口（供 API 层调用）。"""
    return _file_size(path)


def _released_bytes(before: dict[str, int | None], after: dict[str, int | None]) -> int:
    """汇总前后两次内存快照中减少的字节数。

    只累加正向差值：清理后内存反而上涨（如日志缓冲重建）不计入释放量，
    避免界面出现负数这种没意义的指标。

    Args:
        before: 清理前的进程名到字节数映射。
        after: 清理后的同口径映射。

    Returns:
        释放的总字节数。
    """
    released = 0
    for name, previous in before.items():
        current = after.get(name)
        if previous is None or current is None:
            continue
        released += max(previous - current, 0)
    return released


def released_bytes(before: dict[str, int | None], after: dict[str, int | None]) -> int:
    """公开内存释放量计算入口。"""
    return _released_bytes(before, after)


async def _read_last_cleanup_ms() -> int | None:
    """读取上次内存清理时间（UTC 毫秒）。

    Returns:
        从未清理过或读取失败时返回 ``None``，由界面显示为「尚未执行」。
    """
    with contextlib.suppress(Exception):
        raw = await _system_config_repository().get(_LAST_CLEANUP_KEY)
        if raw is not None:
            return int(raw)
    return None


async def read_last_cleanup_ms() -> int | None:
    """公开上次清理时间读取入口。"""
    return await _read_last_cleanup_ms()


async def _save_last_cleanup_ms(now_ms: int) -> None:
    """把清理时间写入 ``sys_config``。

    写库失败（如数据库只读）不应让清理整体失败，因此这里吞掉异常，
    界面退回显示本次时间。

    Args:
        now_ms: 本次清理的 UTC 毫秒时间戳。
    """
    with contextlib.suppress(Exception):
        await _system_config_repository().set(
            _LAST_CLEANUP_KEY,
            str(now_ms),
            description="上次内存清理时间（UTC 毫秒）",
        )


async def save_last_cleanup_ms(now_ms: int) -> None:
    """公开上次清理时间写入入口。"""
    await _save_last_cleanup_ms(now_ms)


async def shrink_db_memory() -> None:
    """归还 SQLite 页缓存并截断 WAL（供系统清理服务调用，避免 API 层直连 infra.db）。"""
    from astra_trade.backend.infra.db import shrink_memory

    await shrink_memory()


async def get_ui_settings() -> dict[str, Any]:
    """读取 UI 设置（持久化在 ``sys_config``）。"""
    repository = _system_config_repository()
    values = await repository.get_prefix("ui.")
    prompt = values.get("ui.close_prompt", "true").lower()
    tray_notify = values.get("ui.tray_notify", "true").lower()
    collapsed = values.get("ui.sidebar_collapsed", "false").lower()
    market_collapsed = values.get("ui.market_side_collapsed", "false").lower()
    kline_session_mode = normalize_kline_session_mode(
        values.get("market.kline_session_mode", "utc_8")
    ).value
    if "market.kline_session_mode" not in values:
        saved_mode = await repository.get("market.kline_session_mode")
        if saved_mode:
            kline_session_mode = normalize_kline_session_mode(saved_mode).value
    return {
        "theme": values.get("ui.theme", "light"),
        "close_action": values.get("ui.close_action", "background"),
        "close_prompt": prompt not in {"false", "0", "no"},
        "tray_notify": tray_notify not in {"false", "0", "no"},
        "depth_color": values.get("ui.depth_color", "cn"),
        "kline_session_mode": kline_session_mode,
        "sidebar_collapsed": collapsed not in {"false", "0", "no"},
        "market_side_collapsed": market_collapsed not in {"false", "0", "no"},
    }


async def update_ui_settings(body: Mapping[str, Any]) -> dict[str, Any]:
    """校验并写入 UI 设置，返回写入后的完整设置。

    Raises:
        ValueError: 某字段取值非法。
    """
    repository = _system_config_repository()
    before = await get_ui_settings()
    if "theme" in body:
        theme = str(body["theme"]).lower()
        if theme not in {"light", "dark"}:
            raise ValueError("theme 必须是 light 或 dark")
        await repository.set("ui.theme", theme, description="AstraTrade UI theme")
    if "close_action" in body:
        action = str(body["close_action"]).lower()
        if action not in {"background", "exit"}:
            raise ValueError("close_action 必须是 background 或 exit")
        await repository.set("ui.close_action", action, description="AstraTrade close action")
    if "depth_color" in body:
        depth_color = str(body["depth_color"]).lower()
        if depth_color not in {"cn", "intl"}:
            raise ValueError("depth_color 必须是 cn 或 intl")
        await repository.set(
            "ui.depth_color",
            depth_color,
            description="AstraTrade depth color scheme",
        )
    if "close_prompt" in body:
        raw_prompt = body["close_prompt"]
        prompt = (
            str(raw_prompt).lower() not in {"false", "0", "no"}
            if isinstance(raw_prompt, str)
            else bool(raw_prompt)
        )
        await repository.set(
            "ui.close_prompt",
            "true" if prompt else "false",
            description="AstraTrade show close prompt",
        )
    if "tray_notify" in body:
        raw_notify = body["tray_notify"]
        tray_notify = (
            str(raw_notify).lower() not in {"false", "0", "no"}
            if isinstance(raw_notify, str)
            else bool(raw_notify)
        )
        await repository.set(
            "ui.tray_notify",
            "true" if tray_notify else "false",
            description="AstraTrade show tray minimize notification",
        )
    if "kline_session_mode" in body:
        raw_mode = str(body["kline_session_mode"]).strip().lower()
        valid_modes = {item.value for item in KlineSessionMode}
        if raw_mode not in valid_modes:
            raise ValueError("kline_session_mode 必须是 rolling_24h、utc_0 或 utc_8")
        await repository.set(
            "market.kline_session_mode",
            raw_mode,
            description="AstraTrade kline session & change% baseline mode",
        )
    if "sidebar_collapsed" in body:
        raw_collapsed = body["sidebar_collapsed"]
        collapsed = (
            str(raw_collapsed).lower() not in {"false", "0", "no"}
            if isinstance(raw_collapsed, str)
            else bool(raw_collapsed)
        )
        await repository.set(
            "ui.sidebar_collapsed",
            "true" if collapsed else "false",
            description="AstraTrade sidebar collapsed",
        )
    if "market_side_collapsed" in body:
        raw_market_collapsed = body["market_side_collapsed"]
        market_collapsed = (
            str(raw_market_collapsed).lower() not in {"false", "0", "no"}
            if isinstance(raw_market_collapsed, str)
            else bool(raw_market_collapsed)
        )
        await repository.set(
            "ui.market_side_collapsed",
            "true" if market_collapsed else "false",
            description="AstraTrade market side panel collapsed",
        )
    after = await get_ui_settings()
    await _record_ui_setting_changes(before, after, body)
    return after


async def _record_ui_setting_changes(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    body: Mapping[str, Any],
) -> None:
    """把本次实际发生变化的 UI 设置写入变更留痕；失败不影响设置保存结果。"""
    from astra_trade.backend.modules.system.service.config_change_service import (
        record_config_change,
    )

    for field_name, config_key in _UI_FIELD_TO_CONFIG_KEY.items():
        if field_name not in body:
            continue
        old_value = before.get(field_name)
        new_value = after.get(field_name)
        if old_value == new_value:
            continue
        try:
            await record_config_change(
                config_key,
                old_value,
                new_value,
                reason="update_ui_settings",
            )
        except Exception as exc:
            logger.warning(
                "system.config_change_record_failed",
                config_key=config_key,
                error=str(exc),
            )

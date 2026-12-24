"""Skill 市场与官方 MCP Registry 可视化浏览/一键安装弹窗（含异步 Loading 按钮与独立市场源管理）。"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any

import httpx
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.config.settings import get_settings
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.styles.tokens import ThemeTokens

DEFAULT_SKILL_SOURCE = "skills.sh"
_BUILTIN_ENTRY: dict[str, str] = {
    "name": "skills.sh（默认）",
    "url": DEFAULT_SKILL_SOURCE,
    "kind": "builtin",
}
_LEGACY_REMOVED = frozenset({"anthropics/skills", "binance/binance-skills-hub"})
_SETTINGS_ORG = "AstraTrade"
_SETTINGS_APP = "AstraTradeDesktop"
_KEY_SOURCES = "skill_market/sources"
_KEY_LAST_SOURCE = "skill_market/last_source"


def _extract_detail(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            data = response.json()
            if isinstance(data, dict) and data.get("detail"):
                return str(data["detail"])
        except Exception:
            pass
    return str(exc)


def _collapse_summary(text: str, *, max_chars: int = 120) -> str:
    flat = " ".join((text or "").split())
    if len(flat) <= max_chars:
        return flat
    return f"{flat[: max_chars - 1]}…"


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


class _AsyncCall(QObject):
    """在后台线程执行 HTTP 请求并通过 Qt 信号安全回到主线程，保证 Loading 动画流畅旋转。"""

    finished = Signal(object)
    failed = Signal(object)

    def __init__(self, parent: QWidget, fn: Callable[[], Any]) -> None:
        super().__init__(parent)
        self._fn = fn

    def start(self) -> None:
        def _run() -> None:
            try:
                res = self._fn()
            except Exception as exc:
                self.failed.emit(exc)
            else:
                self.finished.emit(res)

        threading.Thread(target=_run, daemon=True).start()


def _classify_source(url: str) -> str:
    low = url.strip().lower()
    if low in {"skills.sh", "https://skills.sh"}:
        return "builtin"
    if low.startswith("https://"):
        return "index"
    return "github"


def _source_kind_badge(kind: str) -> tuple[str, str]:
    if kind == "builtin":
        return ("官方聚合", "success")
    if kind == "index":
        return ("HTTPS 索引", "info")
    return ("GitHub 仓库", "neutral")


def _normalize_github_repo(raw: str) -> str:
    """允许直接粘贴 ``https://github.com/owner/repo``，自动归一化为 ``owner/repo``。"""
    text = (raw or "").strip().rstrip("/")
    for prefix in ("https://github.com/", "http://github.com/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :].strip("/")
            break
    if text.endswith(".git"):
        text = text[:-4]
    parts = [p for p in text.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return text


def _validate_source_url(target: str, *, kind: str | None = None) -> str | None:
    clean = (target or "").strip()
    if not clean:
        if kind == "index":
            return "请输入 HTTPS index.json 地址"
        if kind == "github":
            return "请输入 GitHub 仓库路径（owner/repo）"
        return "请输入 GitHub 仓库（owner/repo）或 HTTPS index.json 地址"
    if clean.lower() in {"skills.sh", "https://skills.sh"}:
        return None
    if clean.lower().startswith("http://"):
        return "仅支持 HTTPS 地址，不支持明文 http://"
    if kind == "index":
        if not clean.lower().startswith("https://"):
            return "HTTPS 索引地址必须以 https:// 开头"
        return None
    if kind == "github":
        normalized = _normalize_github_repo(clean)
        if normalized.count("/") != 1:
            return "GitHub 仓库格式应为 owner/repo（如 anthropics/skills）"
        return None
    if not clean.lower().startswith("https://") and clean.count("/") != 1:
        return "GitHub 仓库格式应为 owner/repo（如 anthropics/skills）"
    return None


def _load_saved_skill_sources(
    settings: QSettings | None = None,
) -> tuple[list[dict[str, str]], str]:
    """读取已保存的 Skill 市场源列表（兼容旧字符串列表）与上次选中地址。"""
    store = settings or QSettings(_SETTINGS_ORG, _SETTINGS_APP)
    raw = store.value(_KEY_SOURCES, "")
    sources: list[dict[str, str]] = [dict(_BUILTIN_ENTRY)]
    seen: set[str] = {DEFAULT_SKILL_SOURCE}
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict):
                        url = str(item.get("url") or "").strip()
                        name = str(item.get("name") or url).strip()
                    else:
                        url = str(item or "").strip()
                        name = url
                    if not url or url in seen or url in _LEGACY_REMOVED:
                        continue
                    seen.add(url)
                    sources.append({"name": name or url, "url": url, "kind": _classify_source(url)})
        except ValueError:
            pass
    last = str(store.value(_KEY_LAST_SOURCE, DEFAULT_SKILL_SOURCE) or "").strip()
    if not last or last in _LEGACY_REMOVED or last not in seen:
        last = DEFAULT_SKILL_SOURCE
    return sources, last


def _save_skill_sources(
    sources: list[dict[str, str]],
    last_source: str,
    settings: QSettings | None = None,
) -> None:
    """持久化 Skill 市场源列表与上次选中地址。"""
    store = settings or QSettings(_SETTINGS_ORG, _SETTINGS_APP)
    normalized: list[dict[str, str]] = [dict(_BUILTIN_ENTRY)]
    seen: set[str] = {DEFAULT_SKILL_SOURCE}
    for item in sources:
        url = str(item.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        name = str(item.get("name") or url).strip()
        normalized.append({"name": name or url, "url": url, "kind": _classify_source(url)})
    store.setValue(_KEY_SOURCES, json.dumps(normalized, ensure_ascii=False))
    store.setValue(
        _KEY_LAST_SOURCE,
        last_source if last_source in seen else DEFAULT_SKILL_SOURCE,
    )
    store.sync()


class SkillSourcesManagerDialog(QDialog):
    """独立的 Skill 市场源管理弹窗：新增自定义源、切换使用或删除。"""

    def __init__(
        self,
        *,
        sources: list[dict[str, str]],
        active_url: str,
        tokens: ThemeTokens,
        settings: QSettings,
        parent: QWidget | None = None,
    ) -> None:
        """创建市场源管理弹窗。"""
        super().__init__(parent)
        self.setWindowTitle("管理 Skill 市场源")
        self.resize(680, 460)
        self._tokens = tokens
        self._settings = settings
        self.sources: list[dict[str, str]] = [dict(s) for s in sources]
        self.active_url = active_url or DEFAULT_SKILL_SOURCE
        self.changed = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        form_card = QFrame(self)
        form_card.setObjectName("SubCard")
        form_outer = QVBoxLayout(form_card)
        form_outer.setContentsMargins(12, 10, 12, 10)
        form_outer.setSpacing(8)
        form_title = QLabel("添加自定义市场源", form_card)
        form_title.setObjectName("CardTitle")
        form_outer.addWidget(form_title)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.kind_combo = ComboBox(form_card)
        self.kind_combo.addItem("GitHub 仓库", "github")
        self.kind_combo.addItem("HTTPS 索引", "index")
        self.kind_combo.setMinimumWidth(148)
        self.kind_combo.currentIndexChanged.connect(self._sync_url_placeholder)
        self.name_input = QLineEdit(form_card)
        self.name_input.setPlaceholderText("别名（可选，如 团队私有索引）")
        row1.addWidget(self.kind_combo)
        row1.addWidget(self.name_input, 1)
        form_outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.url_input = QLineEdit(form_card)
        self.url_input.returnPressed.connect(self._add_source)
        self.add_btn = QPushButton("添加", form_card)
        self.add_btn.setObjectName("Primary")
        self.add_btn.setMinimumWidth(76)
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.clicked.connect(self._add_source)
        row2.addWidget(self.url_input, 1)
        row2.addWidget(self.add_btn)
        form_outer.addLayout(row2)
        self._sync_url_placeholder()

        self.error_label = QLabel("", form_card)
        self.error_label.setObjectName("DangerText")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        form_outer.addWidget(self.error_label)
        root.addWidget(form_card)

        list_title = QLabel("已配置市场源", self)
        list_title.setObjectName("Muted")
        root.addWidget(list_title)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list_host = QWidget(scroll)
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 4, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch(1)
        scroll.setWidget(self._list_host)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        tip = QLabel("内置源 skills.sh 免 GitHub 匿名限流，不可删除。", self)
        tip.setObjectName("Muted")
        close_btn = QPushButton("完成", self)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(tip, 1)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self._render_sources()

    def _sync_url_placeholder(self) -> None:
        kind = str(self.kind_combo.currentData() or "github")
        if kind == "index":
            self.url_input.setPlaceholderText("https://example.com/skills/index.json")
        else:
            self.url_input.setPlaceholderText("owner/repo 或完整 GitHub 仓库链接")

    def _add_source(self) -> None:
        kind = str(self.kind_combo.currentData() or "github")
        raw_url = self.url_input.text().strip()
        err = _validate_source_url(raw_url, kind=kind)
        if err:
            self.error_label.setText(err)
            self.error_label.show()
            return
        url = _normalize_github_repo(raw_url) if kind == "github" else raw_url
        if any(s["url"] == url for s in self.sources):
            self.error_label.setText("该市场源已存在")
            self.error_label.show()
            return
        self.error_label.hide()
        name = self.name_input.text().strip() or url
        self.sources.append({"name": name, "url": url, "kind": kind})
        self.active_url = url
        self.changed = True
        _save_skill_sources(self.sources, self.active_url, self._settings)
        self.name_input.clear()
        self.url_input.clear()
        self._render_sources()
        show_toast(self, f"已添加市场源：{name}", self._tokens, level="success")

    def _use_source(self, url: str) -> None:
        self.active_url = url
        self.changed = True
        _save_skill_sources(self.sources, self.active_url, self._settings)
        self.accept()

    def _delete_source(self, url: str) -> None:
        if url == DEFAULT_SKILL_SOURCE:
            return
        self.sources = [s for s in self.sources if s["url"] != url]
        if self.active_url == url:
            self.active_url = DEFAULT_SKILL_SOURCE
        self.changed = True
        _save_skill_sources(self.sources, self.active_url, self._settings)
        self._render_sources()
        show_toast(self, "已移除自定义市场源", self._tokens, level="info")

    def _render_sources(self) -> None:
        while self._list_layout.count() > 1:
            it = self._list_layout.takeAt(0)
            if it and it.widget() is not None:
                it.widget().deleteLater()
        for src in self.sources:
            url = src["url"]
            name = src["name"]
            kind = src.get("kind") or _classify_source(url)
            badge_text, badge_tone = _source_kind_badge(kind)
            is_builtin = kind == "builtin"
            is_active = url == self.active_url

            card = QFrame(self._list_host)
            card.setObjectName("SubCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 9, 12, 9)
            row.setSpacing(10)

            info = QVBoxLayout()
            info.setSpacing(2)
            t_row = QHBoxLayout()
            t_row.setSpacing(6)
            t_lbl = QLabel(name, card)
            t_lbl.setObjectName("CardTitle")
            t_row.addWidget(t_lbl)
            t_row.addWidget(StatusBadge(badge_text, badge_tone, card))
            if is_active:
                t_row.addWidget(StatusBadge("当前使用", "accent", card))
            t_row.addStretch(1)
            info.addLayout(t_row)
            sub_lbl = QLabel(url, card)
            sub_lbl.setObjectName("Muted")
            info.addWidget(sub_lbl)
            row.addLayout(info, 1)

            if not is_active:
                use_btn = QPushButton("使用", card)
                use_btn.setObjectName("Ghost")
                use_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                use_btn.clicked.connect(lambda _c=False, u=url: self._use_source(u))
                row.addWidget(use_btn)

            if is_builtin:
                row.addWidget(StatusBadge("内置", "neutral", card))
            else:
                del_btn = QPushButton("删除", card)
                del_btn.setObjectName("Ghost")
                del_btn.setProperty("tone", "danger")
                del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                del_btn.clicked.connect(lambda _c=False, u=url: self._delete_source(u))
                row.addWidget(del_btn)

            idx = max(0, self._list_layout.count() - 1)
            self._list_layout.insertWidget(idx, card)


class SkillMarketDialog(QDialog):
    """Skill 市场浏览与一键安装弹窗（异步 Loading + 只读源选择 + 独立管理源）。"""

    def __init__(
        self,
        *,
        token: str,
        tokens: ThemeTokens,
        installed_names: set[str] | None = None,
        settings: QSettings | None = None,
        auto_load: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        """创建 Skill 市场弹窗，打开后自动加载上次使用的市场源。"""
        super().__init__(parent)
        self.setWindowTitle("Skill 市场浏览与安装")
        self.resize(820, 580)
        self._token = token
        self._tokens = tokens
        self._settings = settings or QSettings(_SETTINGS_ORG, _SETTINGS_APP)
        self._sources, self._last_source = _load_saved_skill_sources(self._settings)
        self._installed = set(installed_names or ())
        self._items: list[dict[str, Any]] = []
        self._active_calls: list[_AsyncCall] = []
        self._closing = False
        self.did_install = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.source_combo = ComboBox(self)
        self.source_combo.setMinimumWidth(170)
        self.source_combo.setMaximumWidth(230)
        self.source_combo.setToolTip("选择当前浏览的 Skill 市场源")
        self._rebuild_source_combo(self._last_source)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)

        self.manage_sources_btn = QPushButton("管理源", self)
        self.manage_sources_btn.setObjectName("Ghost")
        self.manage_sources_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.manage_sources_btn.setToolTip("添加、切换或删除自定义市场源")
        self.manage_sources_btn.clicked.connect(self._open_source_manager)

        self.filter_input = QLineEdit(self)
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.textChanged.connect(self._on_filter_text_changed)
        self.filter_input.returnPressed.connect(self._load_items)

        self.load_btn = LoadingButton("搜索", self, color=tokens.on_accent)
        self.load_btn.setObjectName("Primary")
        self.load_btn.setMinimumWidth(88)
        self.load_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_btn.clicked.connect(self._load_items)

        top_row.addWidget(self.source_combo)
        top_row.addWidget(self.manage_sources_btn)
        top_row.addWidget(self.filter_input, 1)
        top_row.addWidget(self.load_btn)
        root.addLayout(top_row)

        self.status_label = QLabel("准备就绪", self)
        self.status_label.setObjectName("Muted")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self._sync_search_ui()

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list_host = QWidget(self.scroll)
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 2, 6, 2)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch(1)
        self.scroll.setWidget(self._list_host)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        note = QLabel(
            "提示：默认通过 skills.sh 搜索（免 GitHub 限流），可在「管理源」中添加自定义仓库或 HTTPS 索引。",
            self,
        )
        note.setObjectName("Muted")
        close_btn = QPushButton("关闭", self)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(note, 1)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        if auto_load:
            self.status_label.setText("正在加载市场源…")
            QTimer.singleShot(0, self._load_items)

    def closeEvent(self, event: Any) -> None:
        """关闭弹窗时标记状态，忽略未完成的异步回调。"""
        self._closing = True
        super().closeEvent(event)

    def done(self, result: int) -> None:
        """结束对话框时标记状态，忽略未完成的异步回调。"""
        self._closing = True
        super().done(result)

    def current_source_url(self) -> str:
        """返回当前选中的市场源 URL/标识。"""
        return str(self.source_combo.currentData() or DEFAULT_SKILL_SOURCE)

    def _rebuild_source_combo(self, active_url: str) -> None:
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        for src in self._sources:
            self.source_combo.addItem(src["name"], src["url"])
            idx = self.source_combo.count() - 1
            self.source_combo.setItemData(idx, src["url"], Qt.ItemDataRole.ToolTipRole)
        match = self.source_combo.findData(active_url)
        self.source_combo.setCurrentIndex(match if match >= 0 else 0)
        self.source_combo.blockSignals(False)

    def _is_skills_sh(self, target: str) -> bool:
        return target.strip().lower() in {"skills.sh", "https://skills.sh"}

    def _sync_search_ui(self) -> None:
        if self._is_skills_sh(self.current_source_url()):
            self.filter_input.setPlaceholderText(
                "搜索关键词（如 trading、btc、excel，留空查 trading）"
            )
            self.load_btn.setText("搜索")
        else:
            self.filter_input.setPlaceholderText("筛选已加载 Skill 名称或描述…")
            self.load_btn.setText("刷新列表")

    def _on_source_changed(self, _index: int) -> None:
        self._last_source = self.current_source_url()
        _save_skill_sources(self._sources, self._last_source, self._settings)
        self._sync_search_ui()
        self._load_items()

    def _open_source_manager(self) -> None:
        dlg = SkillSourcesManagerDialog(
            sources=self._sources,
            active_url=self.current_source_url(),
            tokens=self._tokens,
            settings=self._settings,
            parent=self,
        )
        dlg.exec()
        if dlg.changed:
            self._sources = dlg.sources
            self._last_source = dlg.active_url
            self._rebuild_source_combo(self._last_source)
            self._sync_search_ui()
            self._load_items()

    def _on_filter_text_changed(self, _text: str) -> None:
        if not self._is_skills_sh(self.current_source_url()):
            self._render_items()

    def _load_items(self) -> None:
        target = self.current_source_url()
        err = _validate_source_url(target)
        if err:
            self.status_label.setText(err)
            return
        self._last_source = target
        _save_skill_sources(self._sources, self._last_source, self._settings)

        base = get_settings().backend_url.rstrip("/")
        kw = self.filter_input.text().strip() or "trading"
        token = self._token
        is_sh = self._is_skills_sh(target)
        self.status_label.setText("加载中…")
        self.load_btn.set_loading(True, "加载中…")

        def _fetch() -> list[dict[str, Any]]:
            with httpx.Client(timeout=15.0, trust_env=False) as client:
                if is_sh:
                    resp = client.get(
                        f"{base}/api/skills/market",
                        headers={"X-Astra-Token": token},
                        params={"q": kw, "limit": 30},
                    )
                elif target.lower().startswith("https://"):
                    resp = client.get(
                        f"{base}/api/skills/index",
                        headers={"X-Astra-Token": token},
                        params={"index_url": target},
                    )
                else:
                    resp = client.get(
                        f"{base}/api/skills/github",
                        headers={"X-Astra-Token": token},
                        params={"repo": target},
                    )
                resp.raise_for_status()
                raw = resp.json()
            return [dict(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []

        call = _AsyncCall(self, _fetch)
        self._active_calls.append(call)

        def _ok(items: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            self.load_btn.set_loading(False)
            self._items = list(items) if isinstance(items, list) else []
            self._render_items()

        def _err(exc: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            self.load_btn.set_loading(False)
            self._items = []
            self._render_items()
            detail = _extract_detail(exc) if isinstance(exc, Exception) else str(exc)
            self.status_label.setText(f"加载失败：{detail}")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _render_items(self) -> None:
        while self._list_layout.count() > 1:
            it = self._list_layout.takeAt(0)
            if it and it.widget() is not None:
                it.widget().deleteLater()
        needle = (
            ""
            if self._is_skills_sh(self.current_source_url())
            else self.filter_input.text().strip().lower()
        )
        shown = [
            x
            for x in self._items
            if not needle
            or needle in str(x.get("name") or "").lower()
            or needle in str(x.get("description") or "").lower()
        ]
        self.status_label.setText(f"共 {len(shown)} / {len(self._items)} 项")
        for item in shown:
            name = str(item.get("name") or "")
            raw_desc = str(item.get("description") or item.get("path") or "")
            desc = _collapse_summary(raw_desc) or "Skill 扩展包"
            html_url = str(item.get("html_url") or "")
            risk = str(item.get("max_risk_level") or "")
            ver = str(item.get("version") or "")
            installs = int(item.get("installs") or 0)
            is_installed = name in self._installed

            card = QFrame(self._list_host)
            card.setObjectName("SubCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 10, 14, 10)
            row.setSpacing(10)

            info = QVBoxLayout()
            info.setSpacing(3)
            title_row = QHBoxLayout()
            title_row.setSpacing(6)
            title_lbl = QLabel(name, card)
            title_lbl.setObjectName("CardTitle")
            title_row.addWidget(title_lbl)
            if installs > 0:
                title_row.addWidget(StatusBadge(f"{installs:,} 安装", "success", card))
            if ver:
                title_row.addWidget(StatusBadge(f"v{ver}", "neutral", card))
            if risk:
                title_row.addWidget(StatusBadge(risk, "info", card))
            title_row.addStretch(1)
            info.addLayout(title_row)
            desc_lbl = QLabel(desc, card)
            desc_lbl.setObjectName("Muted")
            desc_lbl.setToolTip(raw_desc)
            desc_lbl.setWordWrap(True)
            info.addWidget(desc_lbl)
            row.addLayout(info, 1)

            if html_url:
                link_btn = QPushButton("查看", card)
                link_btn.setObjectName("Ghost")
                link_btn.setMinimumWidth(58)
                link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                link_btn.clicked.connect(
                    lambda _c=False, u=html_url: QDesktopServices.openUrl(QUrl(u))
                )
                row.addWidget(link_btn)

            install_btn = LoadingButton(
                "已安装" if is_installed else "安装",
                card,
                color=self._tokens.on_accent,
            )
            install_btn.setObjectName("Ghost" if is_installed else "Primary")
            install_btn.setMinimumWidth(92)
            install_btn.setEnabled(not is_installed)
            install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            install_btn.clicked.connect(
                lambda _c=False, data=item, btn=install_btn: self._install_item(data, btn)
            )
            row.addWidget(install_btn)

            idx = max(0, self._list_layout.count() - 1)
            self._list_layout.insertWidget(idx, card)

    def _install_item(self, item: dict[str, Any], btn: LoadingButton) -> None:
        base = get_settings().backend_url.rstrip("/")
        hdrs = {"X-Astra-Token": self._token}
        name = str(item.get("name") or "")
        btn.set_loading(True, "安装中…")

        def _do_install() -> None:
            with httpx.Client(timeout=25.0, trust_env=False) as client:
                if item.get("download_url") and item.get("sha256"):
                    resp = client.post(
                        f"{base}/api/skills/index/install",
                        headers=hdrs,
                        json={
                            "download_url": str(item["download_url"]),
                            "sha256": str(item["sha256"]),
                        },
                    )
                elif item.get("source_type") == "skills_sh":
                    resp = client.post(
                        f"{base}/api/skills/market/install",
                        headers=hdrs,
                        json={
                            "repo": str(item.get("repo") or ""),
                            "skill_id": str(item.get("skill_id") or name),
                        },
                    )
                else:
                    resp = client.post(
                        f"{base}/api/skills/github/install",
                        headers=hdrs,
                        json={"raw_skill_md": str(item.get("raw_skill_md") or "")},
                    )
                resp.raise_for_status()

        call = _AsyncCall(self, _do_install)
        self._active_calls.append(call)

        def _ok(_res: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            self._installed.add(name)
            self.did_install = True
            btn.set_loading(False)
            btn.setText("已安装")
            btn.setObjectName("Ghost")
            btn.setEnabled(False)
            _repolish(btn)
            show_toast(self, f"已安装 Skill：{name}（默认停用）", self._tokens, level="success")

        def _err(exc: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            btn.set_loading(False)
            detail = _extract_detail(exc) if isinstance(exc, Exception) else str(exc)
            show_toast(self, f"安装失败：{detail}", self._tokens, level="error")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()


class McpRegistryDialog(QDialog):
    """官方 MCP Registry 浏览与一键添加弹窗（异步 Loading + 游标加载更多）。"""

    def __init__(
        self,
        *,
        token: str,
        tokens: ThemeTokens,
        existing_names: set[str] | None = None,
        auto_load: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        """创建 MCP Registry 弹窗，打开后自动浏览最新清单。"""
        super().__init__(parent)
        self.setWindowTitle("官方 MCP Registry 浏览与添加")
        self.resize(820, 580)
        self._token = token
        self._tokens = tokens
        self._existing = set(existing_names or ())
        self._items: list[dict[str, Any]] = []
        self._seen_keys: set[tuple[str, str]] = set()
        self._next_cursor = ""
        self._active_search = ""
        self._active_calls: list[_AsyncCall] = []
        self._closing = False
        self.did_add = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.search_input = QLineEdit(self)
        self.search_input.setPlaceholderText("输入关键词搜索（≥3 字符远端搜索，留空浏览最新）")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.returnPressed.connect(lambda: self._load_items(append=False))
        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_btn = LoadingButton("搜索", self, color=tokens.on_accent)
        self.search_btn.setObjectName("Primary")
        self.search_btn.setMinimumWidth(88)
        self.search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.search_btn.clicked.connect(lambda: self._load_items(append=False))
        top.addWidget(self.search_input, 1)
        top.addWidget(self.search_btn)
        root.addLayout(top)

        self.status_label = QLabel("准备就绪", self)
        self.status_label.setObjectName("Muted")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list_host = QWidget(self.scroll)
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 2, 6, 2)
        self._list_layout.setSpacing(8)

        self.load_more_btn = LoadingButton("加载更多", self._list_host, color=tokens.accent)
        self.load_more_btn.setObjectName("Ghost")
        self.load_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_more_btn.clicked.connect(lambda: self._load_items(append=True))
        self.load_more_btn.hide()
        self._list_layout.addWidget(self.load_more_btn)
        self._list_layout.addStretch(1)
        self.scroll.setWidget(self._list_host)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        note = QLabel("提示：添加后仅登记外部工具源元信息，默认仅对对话模式开放。", self)
        note.setObjectName("Muted")
        close_btn = QPushButton("关闭", self)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(note, 1)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        if auto_load:
            self.status_label.setText("正在加载官方 Registry…")
            QTimer.singleShot(0, lambda: self._load_items(append=False))

    def closeEvent(self, event: Any) -> None:
        """关闭弹窗时标记状态，忽略未完成的异步回调。"""
        self._closing = True
        super().closeEvent(event)

    def done(self, result: int) -> None:
        """结束对话框时标记状态，忽略未完成的异步回调。"""
        self._closing = True
        super().done(result)

    def _on_search_text_changed(self, text: str) -> None:
        needle = text.strip()
        if not needle or len(needle) < 3:
            self._render_items()

    def _load_items(self, *, append: bool = False) -> None:
        base = get_settings().backend_url.rstrip("/")
        keyword = self.search_input.text().strip()
        if append and not self._next_cursor:
            return
        cursor = self._next_cursor if append else ""
        if not append:
            self._active_search = keyword
            self._next_cursor = ""
        search_q = self._active_search
        token = self._token
        self.status_label.setText("加载更多…" if append else "查询中…")
        if append:
            self.load_more_btn.set_loading(True, "加载中…")
        else:
            self.search_btn.set_loading(True, "查询中…")

        def _fetch() -> Any:
            with httpx.Client(timeout=15.0, trust_env=False) as client:
                resp = client.get(
                    f"{base}/api/tool-sources/registry",
                    headers={"X-Astra-Token": token},
                    params={
                        "search": search_q,
                        "cursor": cursor,
                        "limit": 30,
                        "include_meta": True,
                    },
                )
                resp.raise_for_status()
                return resp.json()

        call = _AsyncCall(self, _fetch)
        self._active_calls.append(call)

        def _ok(payload: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            self.search_btn.set_loading(False)
            self.load_more_btn.set_loading(False)
            if isinstance(payload, dict):
                raw = payload.get("items") or []
                self._next_cursor = str(payload.get("next_cursor") or "").strip()
            else:
                raw = payload if isinstance(payload, list) else []
                self._next_cursor = ""

            if not append:
                self._items = []
                self._seen_keys.clear()
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                key = (str(entry.get("name") or ""), str(entry.get("version") or ""))
                if key in self._seen_keys:
                    continue
                self._seen_keys.add(key)
                self._items.append(dict(entry))
            self._render_items()

        def _err(exc: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            self.search_btn.set_loading(False)
            self.load_more_btn.set_loading(False)
            if not append:
                self._items = []
                self._seen_keys.clear()
                self._next_cursor = ""
                self._render_items()
            detail = _extract_detail(exc) if isinstance(exc, Exception) else str(exc)
            self.status_label.setText(f"查询失败：{detail}")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _render_items(self) -> None:
        while self._list_layout.count() > 2:
            it = self._list_layout.takeAt(0)
            if it and it.widget() is not None and it.widget() is not self.load_more_btn:
                it.widget().deleteLater()

        needle = self.search_input.text().strip().lower()
        local_filter = needle if 0 < len(needle) < 3 else ""
        shown = [
            x
            for x in self._items
            if not local_filter
            or local_filter in str(x.get("name") or "").lower()
            or local_filter in str(x.get("description") or "").lower()
        ]
        if local_filter:
            self.status_label.setText(
                f"本地筛选 {len(shown)} / {len(self._items)} 项（≥3 字符可远端搜索）"
            )
        elif self._next_cursor:
            self.status_label.setText(f"已加载 {len(shown)} 项 · 还有更多")
        else:
            self.status_label.setText(f"共 {len(shown)} 项")

        for item in shown:
            name = str(item.get("name") or "")
            ver = str(item.get("version") or "")
            raw_desc = str(item.get("description") or "")
            desc = _collapse_summary(raw_desc) or "官方 MCP 工具服务"
            repo_url = str(item.get("repository_url") or "")
            added = name in self._existing

            card = QFrame(self._list_host)
            card.setObjectName("SubCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 10, 14, 10)
            row.setSpacing(10)

            info = QVBoxLayout()
            info.setSpacing(3)
            title_row = QHBoxLayout()
            title_row.setSpacing(6)
            title_lbl = QLabel(name, card)
            title_lbl.setObjectName("CardTitle")
            title_row.addWidget(title_lbl)
            if ver:
                title_row.addWidget(StatusBadge(f"v{ver}", "neutral", card))
            title_row.addStretch(1)
            info.addLayout(title_row)
            desc_lbl = QLabel(desc, card)
            desc_lbl.setObjectName("Muted")
            desc_lbl.setToolTip(raw_desc)
            desc_lbl.setWordWrap(True)
            info.addWidget(desc_lbl)
            row.addLayout(info, 1)

            if repo_url:
                repo_btn = QPushButton("仓库", card)
                repo_btn.setObjectName("Ghost")
                repo_btn.setMinimumWidth(58)
                repo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                repo_btn.clicked.connect(
                    lambda _c=False, u=repo_url: QDesktopServices.openUrl(QUrl(u))
                )
                row.addWidget(repo_btn)

            add_btn = LoadingButton(
                "已添加" if added else "添加",
                card,
                color=self._tokens.on_accent,
            )
            add_btn.setObjectName("Ghost" if added else "Primary")
            add_btn.setMinimumWidth(92)
            add_btn.setEnabled(not added)
            add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            add_btn.clicked.connect(
                lambda _c=False, data=item, btn=add_btn: self._add_item(data, btn)
            )
            row.addWidget(add_btn)

            idx = max(0, self._list_layout.count() - 2)
            self._list_layout.insertWidget(idx, card)

        self.load_more_btn.setVisible(bool(self._next_cursor))
        if self._next_cursor:
            self.load_more_btn.setText("加载更多")

    def _add_item(self, item: dict[str, Any], btn: LoadingButton) -> None:
        base = get_settings().backend_url.rstrip("/")
        name = str(item.get("name") or "")
        repo_url = str(item.get("repository_url") or "")
        token = self._token
        btn.set_loading(True, "添加中…")

        def _do_add() -> None:
            with httpx.Client(timeout=10.0, trust_env=False) as client:
                resp = client.post(
                    f"{base}/api/tool-sources",
                    headers={"X-Astra-Token": token},
                    json={
                        "name": name,
                        "kind": "mcp",
                        "transport": "streamable_http" if repo_url.startswith("http") else "stdio",
                        "endpoint": repo_url,
                        "command": [],
                    },
                )
                resp.raise_for_status()

        call = _AsyncCall(self, _do_add)
        self._active_calls.append(call)

        def _ok(_res: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            self._existing.add(name)
            self.did_add = True
            btn.set_loading(False)
            btn.setText("已添加")
            btn.setObjectName("Ghost")
            btn.setEnabled(False)
            _repolish(btn)
            show_toast(self, f"已添加工具源：{name}", self._tokens, level="success")

        def _err(exc: object) -> None:
            if call in self._active_calls:
                self._active_calls.remove(call)
            if self._closing:
                return
            btn.set_loading(False)
            detail = _extract_detail(exc) if isinstance(exc, Exception) else str(exc)
            show_toast(self, f"添加失败：{detail}", self._tokens, level="error")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()


__all__ = [
    "DEFAULT_SKILL_SOURCE",
    "McpRegistryDialog",
    "SkillMarketDialog",
    "SkillSourcesManagerDialog",
]

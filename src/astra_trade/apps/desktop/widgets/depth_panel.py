"""盘口深度面板：买卖各 12 档，累计量背后带深度条。

对照交易所网页盘口：卖盘在上（价格从高到低）、最新价居中、
买盘在下（价格从高到低）；数量列为合约张数，累计列为本侧自最优价起的累计张数。

档位只取 12 档而非交易所返回的 20 档：右栏只有两百多像素宽，
20+20 把每行压到 16px，行距与字号都没有了呼吸空间；
12+12 档 20px 行高合计约 554px，在最小窗口（1280x800）也不会被裁。

配色可在系统设置里切换：默认按 A股 盘口习惯（买盘红、卖盘绿），
也可改为交易所网页习惯（卖盘红、买盘绿）。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from astra_trade.apps.desktop.theme.tokens import ThemeTokens
from astra_trade.apps.desktop.viewmodels.formatting import price_text

# 展示档位：单侧档数（卖 12 + 买 12）。
_LEVELS = 12
# 单行高度：低于 20px 时中文数字会互相挤压。
_ROW_HEIGHT = 20
# 数量列与累计列固定宽度，价格列吃掉剩余空间，三列不会随内容抖动。
_VOLUME_WIDTH = 74
_CUMULATIVE_WIDTH = 74
# 深度条不透明度：只做背景参考，不能盖住数字。
_BAR_ALPHA = 34
# 默认配色：A股 盘口习惯（买盘红、卖盘绿）。
_DEFAULT_SCHEME = "cn"


class _DepthRow(QWidget):
    """一档行情：价格 / 数量 / 累计，累计量背后画深度条。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        *,
        asks: bool,
        parent: QWidget | None = None,
    ) -> None:
        """创建一行档位。"""
        super().__init__(parent)
        self._asks = asks
        self._tokens = tokens
        self._scheme = _DEFAULT_SCHEME
        self._bar = ""
        self._ratio = 0.0

        self.price = QLabel("--", self)
        self.volume = QLabel("--", self)
        self.cumulative = QLabel("--", self)
        self.price.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for label in (self.volume, self.cumulative):
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            label.setFixedWidth(_VOLUME_WIDTH if label is self.volume else _CUMULATIVE_WIDTH)
            label.setObjectName("DepthAsk" if asks else "DepthBid")
        self.price.setObjectName("DepthAsk" if asks else "DepthBid")
        self.setFixedHeight(_ROW_HEIGHT)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.price, 1)
        layout.addWidget(self.volume, 0)
        layout.addWidget(self.cumulative, 0)
        self.apply_theme(tokens)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换时更新价格色与深度条颜色。"""
        self._tokens = tokens
        self._apply_colors()

    def set_color_scheme(self, scheme: str) -> None:
        """切换买卖盘配色方案。

        Args:
            scheme: ``cn`` 买红卖绿（A股）/ ``intl`` 卖红买绿（币安、HTX）。
        """
        self._scheme = scheme if scheme in {"cn", "intl"} else _DEFAULT_SCHEME
        self._apply_colors()

    def _apply_colors(self) -> None:
        """按当前配色方案重算价格色与深度条色。"""
        tokens = self._tokens
        if self._scheme == "intl":
            self._bar = tokens.up if self._asks else tokens.down
        else:
            self._bar = tokens.down if self._asks else tokens.up
        self.price.setStyleSheet(f"color: {self._bar};")
        for label in (self.volume, self.cumulative):
            label.setStyleSheet(f"color: {tokens.muted};")

    def set_placeholder(self) -> None:
        """档位不足时清空为占位符。"""
        self._ratio = 0.0
        self.price.setText("--")
        self.volume.setText("--")
        self.cumulative.setText("--")
        self.update()

    def set_level(
        self,
        price: Decimal,
        volume: Decimal,
        cumulative: Decimal,
        ratio: float,
    ) -> None:
        """写入一档数据，``ratio`` 为累计量相对本侧最深档的占比。"""
        self.price.setText(price_text(price))
        self.volume.setText(f"{volume:,f}")
        self.cumulative.setText(f"{cumulative:,f}")
        self._ratio = max(0.0, min(1.0, ratio))
        self.update()

    def paintEvent(self, event: Any) -> None:
        """在文字背后绘制深度条。"""
        if self._ratio > 0 and self._bar:
            color = QColor(self._bar)
            color.setAlpha(_BAR_ALPHA)
            width = int(self.width() * self._ratio)
            painter = QPainter(self)
            try:
                painter.fillRect(QRect(self.width() - width, 0, width, self.height()), color)
            finally:
                painter.end()
        super().paintEvent(event)


class DepthPanel(QWidget):
    """盘口买卖档位表。"""

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        """创建面板并预分配档位行。"""
        super().__init__(parent)
        self._tokens = tokens
        self._ask_rows: list[_DepthRow] = []
        self._bid_rows: list[_DepthRow] = []
        self._last_price_label = QLabel("--", self)
        self._last_price_label.setObjectName("DepthLastPrice")
        self._last_price_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)

        layout.addWidget(self._make_header())
        # 卖盘：顶行是最深档，底行是最优卖价，紧贴中间的最新价。
        for _ in range(_LEVELS):
            row = _DepthRow(tokens, asks=True, parent=self)
            layout.addWidget(row)
            self._ask_rows.append(row)
        layout.addWidget(self._last_price_label)
        for _ in range(_LEVELS):
            row = _DepthRow(tokens, asks=False, parent=self)
            layout.addWidget(row)
            self._bid_rows.append(row)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    def _make_header(self) -> QWidget:
        """表头：三列标题与数据列对齐。"""
        header = QWidget(self)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for column, title in enumerate(("价格(USDT)", "数量(张)", "累计(张)")):
            label = QLabel(title, header)
            label.setObjectName("DepthHeader")
            if column:
                label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                label.setFixedWidth(_VOLUME_WIDTH if column == 1 else _CUMULATIVE_WIDTH)
            else:
                label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(label, 1 if column == 0 else 0)
        header.setFixedHeight(_ROW_HEIGHT + 2)
        return header

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换时更新颜色。"""
        self._tokens = tokens
        for row in (*self._ask_rows, *self._bid_rows):
            row.apply_theme(tokens)
        self._last_price_label.setStyleSheet(f"color: {tokens.text};")

    def set_color_scheme(self, scheme: str) -> None:
        """切换买卖盘配色；由系统设置广播或页面初始化时调用。"""
        for row in (*self._ask_rows, *self._bid_rows):
            row.set_color_scheme(scheme)

    def set_depth(self, data: dict[str, Any]) -> None:
        """整表替换盘口快照。

        Args:
            data: ``{"bids": [[价, 量], ...], "asks": [...], ...}``。
        """
        self._fill_side(self._ask_rows, self._levels(data.get("asks")), reverse=True)
        self._fill_side(self._bid_rows, self._levels(data.get("bids")), reverse=False)

    def set_last_price(self, value: Any) -> None:
        """更新中间最新价。"""
        try:
            self._last_price_label.setText(price_text(Decimal(str(value))))
        except (InvalidOperation, ValueError, TypeError):
            return

    # ------------------------------------------------------------------
    @staticmethod
    def _levels(raw: Any) -> list[tuple[Decimal, Decimal]]:
        """把 ``[[价, 量], ...]`` 解析为元组列表。"""
        levels: list[tuple[Decimal, Decimal]] = []
        if not isinstance(raw, list):
            return levels
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                try:
                    levels.append((Decimal(str(item[0])), Decimal(str(item[1]))))
                except (InvalidOperation, ValueError):
                    continue
        return levels

    @staticmethod
    def _fill_side(
        rows: list[_DepthRow],
        levels: list[tuple[Decimal, Decimal]],
        *,
        reverse: bool,
    ) -> None:
        """填充一个方向的档位；不足的档位显示占位。

        Args:
            rows: 该方向预分配的行（顺序即屏幕自上而下）。
            levels: 交易所返回的档位，索引 0 为最优价。
            reverse: 为真时把最优价放到最下面（卖盘贴中间）。
        """
        totals: list[tuple[Decimal, Decimal, Decimal]] = []
        cumulative = Decimal("0")
        for price, volume in levels:
            cumulative += volume
            totals.append((price, volume, cumulative))
        # 深度条以最深档归一：越靠近最新价越短，一眼看出挂单堆积在哪。
        ceiling = totals[-1][2] if totals else Decimal("0")
        for index, row in enumerate(rows):
            # 卖盘从最下面一行往上填，保证最优价永远贴着中间的最新价；
            # 档位不足时空行留在顶部，不会在卖盘与最新价之间开一个洞。
            source = len(rows) - 1 - index if reverse else index
            if source >= len(totals):
                row.set_placeholder()
                continue
            price, volume, total = totals[source]
            ratio = float(total / ceiling) if ceiling > 0 else 0.0
            row.set_level(price, volume, total, ratio)


__all__ = ["DepthPanel"]

"""表单与对话框的统一样式助手。"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.styles.tokens import ThemeTokens

# 必填星号用 U+2217（ASTERISK OPERATOR）：字形本身垂直居中；
# U+002A（*）在字体里位于字的上半部，与中文标签并排时视觉上明显偏上。
REQUIRED_MARK = "\u2217"
_MARK_FALLBACK = "*"


class SectionLabel(QLabel):
    """表单分组标题。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        """创建分组标题。"""
        super().__init__(text, parent)
        self.setObjectName("FormSection")


class FormLabel(QWidget):
    """必填星号 + 标签文字的组合标签。

    星号位置固定，颜色由 QSS ``QLabel#FieldMark`` 提供并跟随主题：必填为红色；
    字段中途变成非必填（例如交易所切到模拟盘）时把 ``required`` 置为 False
    变成灰色，而不是隐藏星号——隐藏会让标签文字左右跳动。
    """

    # 星号列宽：固定值保证「红 / 灰」切换时文字起点一致。
    MARK_WIDTH = 7

    def __init__(
        self,
        text: str,
        *,
        required: bool | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """创建组合标签。

        Args:
            text: 标签文字（不含星号）。
            required: True 为必填（红字星号）；False 为已知非必填（灰字星号）；
                None 表示该字段不涉及必填语义，不显示星号。
            parent: 父控件。
        """
        super().__init__(parent)
        self._text = text
        self._required = required
        self._mark_inserted = False

        self.mark = QLabel(self)
        self.mark.setObjectName("FieldMark")
        self.mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mark.setFixedWidth(self.MARK_WIDTH)
        # 字体缺字时回退到普通星号，避免显示成方框。
        metrics = self.mark.fontMetrics()
        self.mark.setText(
            REQUIRED_MARK if metrics.inFontUcs4(ord(REQUIRED_MARK)) else _MARK_FALLBACK
        )

        self.text_label = QLabel(text, self)
        self.text_label.setObjectName("FieldLabel")

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(3)
        self._row.addWidget(self.text_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._row.addStretch(1)
        self.set_required(required)

    @property
    def required(self) -> bool | None:
        """当前必填状态：True 红星、False 灰星、None 不显示星号。"""
        return self._required

    def set_required(self, required: bool | None) -> None:
        """切换必填状态；星号位置固定，红/灰切换不会推动标签文字。"""
        self._required = required
        if required is None:
            self.mark.setVisible(False)
            return
        self._insert_mark()
        # 颜色由 QSS 的属性选择器提供，改属性后需要重新 polish 才会重算样式。
        self.mark.setProperty("required", "true" if required else "false")
        style = self.mark.style()
        if style is not None:
            style.unpolish(self.mark)
            style.polish(self.mark)
        self.mark.setVisible(True)

    def text(self) -> str:
        """返回纯文字标签（不含星号）。"""
        return self._text

    def set_text(self, text: str) -> None:
        """更新标签文字。"""
        self._text = text
        self.text_label.setText(text)

    def _insert_mark(self) -> None:
        """把星号插到文字左侧（只插一次，不涉及必填的字段不会多出占位缩进）。"""
        if self._mark_inserted:
            return
        policy = self.mark.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.mark.setSizePolicy(policy)
        self._row.insertWidget(0, self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        self._mark_inserted = True


class Field(QWidget):
    """标签 + 控件 + 单位 + 帮助文案的字段容器。"""

    def __init__(
        self,
        label: str,
        control: QWidget,
        *,
        unit: str = "",
        hint: str = "",
        width: int = 220,
        required: bool | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """创建字段。

        Args:
            label: 字段名称。
            control: 输入控件。
            unit: 控件右侧的单位文案。
            hint: 控件下方的帮助文案。
            width: 控件最大宽度，避免在宽卡片中被拉伸。
            required: 必填状态；True 红星、False 灰星、None 不显示星号。
            parent: 父控件。
        """
        super().__init__(parent)
        self.control = control
        self._unit = unit

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        self.label = FormLabel(label, required=required, parent=self)
        layout.addWidget(self.label)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        if width > 0:
            control.setFixedWidth(width)
            row.addWidget(control)
        else:
            # width=0 表示由网格列宽决定：控件撑满整列，避免输入框过窄。
            policy = control.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            control.setSizePolicy(policy)
            control.setMinimumWidth(110)
            row.addWidget(control, 1)
        if unit:
            unit_label = QLabel(unit, self)
            unit_label.setObjectName("Unit")
            row.addWidget(unit_label)
        if width > 0:
            row.addStretch(1)
        layout.addLayout(row)

        self.hint = QLabel(hint, self)
        self.hint.setObjectName("FieldHint")
        self.hint.setWordWrap(True)
        self.hint.setVisible(bool(hint))
        layout.addWidget(self.hint)

        self.error = QLabel("", self)
        self.error.setObjectName("FieldError")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

    def set_hint(self, text: str) -> None:
        """更新帮助文案。"""
        self.hint.setText(text)
        self.hint.setVisible(bool(text))

    def set_error(self, message: str | None) -> None:
        """显示或清除校验错误。"""
        self.error.setText(message or "")
        self.error.setVisible(bool(message))

    def set_control_enabled(self, enabled: bool) -> None:
        """启用/禁用字段控件并同步标签颜色。"""
        self.control.setEnabled(enabled)
        self.label.setEnabled(enabled)
        self.hint.setEnabled(enabled)

    def set_required(self, required: bool | None) -> None:
        """切换必填星号：True 红色、False 灰色、None 不显示。"""
        self.label.set_required(required)


class FieldGrid(QWidget):
    """按固定列数自动排布 :class:`Field` 的网格。"""

    def __init__(
        self,
        columns: int = 2,
        parent: QWidget | None = None,
        *,
        spacing: int = 16,
    ) -> None:
        """创建字段网格。"""
        super().__init__(parent)
        self.columns = max(1, columns)
        self._row = 0
        self._column = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(spacing)
        self._grid.setVerticalSpacing(14)
        for column in range(self.columns):
            self._grid.setColumnStretch(column, 1)

    def add(self, field: Field, span: int = 1) -> Field:
        """把字段放入下一个空位，必要时自动换行。"""
        span = max(1, min(span, self.columns))
        if self._column + span > self.columns:
            self._row += 1
            self._column = 0
        # AlignTop：同一行内字段顶部对齐。若不指定，较高的字段（如帮助文案换行更多）
        # 会把同行较矮字段的多余竖直空白平分到其各子项上，导致输入框被下推、彼此错位。
        # 只设纵向标志，横向仍按列宽填充，不影响 width=0 的撑满行为。
        self._grid.addWidget(field, self._row, self._column, 1, span, Qt.AlignmentFlag.AlignTop)
        self._column += span
        if self._column >= self.columns:
            self._row += 1
            self._column = 0
        return field

    def finish_row(self) -> None:
        """强制从下一行继续排布。"""
        if self._column:
            self._row += 1
            self._column = 0


class SwitchRow(QFrame):
    """标题 + 说明 + 开关设置行。"""

    def __init__(
        self,
        title: str,
        description: str,
        control: QWidget,
        *,
        trailing: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """创建设置行。"""
        super().__init__(parent)
        self.setObjectName("SwitchRow")
        self.control = control

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(12)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        title_label = QLabel(title, self)
        title_label.setObjectName("SwitchTitle")
        description_label = QLabel(description, self)
        description_label.setObjectName("Muted")
        description_label.setWordWrap(True)
        text_column.addWidget(title_label)
        text_column.addWidget(description_label)
        layout.addLayout(text_column, 1)

        if trailing is not None:
            layout.addWidget(trailing, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)


class ToggleSwitch(QAbstractButton):
    """自绘开关，替代默认复选框。"""

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        """创建开关。"""
        super().__init__(parent)
        self._tokens = tokens
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(38, 22)
        self.toggled.connect(self.update)

    def set_tokens(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新颜色。"""
        self._tokens = tokens
        self.update()

    def sizeHint(self) -> QSize:
        """默认尺寸。"""
        return QSize(38, 22)

    def paintEvent(self, event: Any) -> None:
        """绘制轨道与滑块。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect())
        if self.isChecked():
            track = QColor(self._tokens.accent)
        else:
            track = QColor(self._tokens.border_strong)
        if not self.isEnabled():
            track = QColor(self._tokens.border)
            painter.setOpacity(0.6)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)

        margin = 3.0
        diameter = rect.height() - margin * 2
        x = rect.width() - margin - diameter if self.isChecked() else margin
        painter.setBrush(QColor(self._tokens.on_accent))
        painter.drawEllipse(QRectF(x, margin, diameter, diameter))


def yes_no_combo(parent: QWidget | None = None, checked: bool = False) -> ComboBox:
    """是否下拉选择；选项数据值为 bool。"""
    combo = ComboBox(parent)
    combo.addItem("否", False)
    combo.addItem("是", True)
    combo.setCurrentIndex(1 if checked else 0)
    return combo


def money_decimals(box: QDoubleSpinBox, maximum: int = 8) -> QDoubleSpinBox:
    """金额输入框按值自适应小数位：至少两位，最多 8 位。"""

    def _sync(_value: float | None = None) -> None:
        number = Decimal(str(box.value())).normalize()
        exponent = number.as_tuple().exponent
        needed = -exponent if isinstance(exponent, int) and exponent < 0 else 0
        places = max(2, min(maximum, needed))
        if box.decimals() != places:
            box.setDecimals(places)

    box.setDecimals(maximum)
    box.valueChanged.connect(_sync)
    _sync()
    return box


def set_money_value(box: QDoubleSpinBox, value: object) -> None:
    """先放宽小数位再赋值，避免被当前精度（如 2 位）截断。

    Args:
        box: 已接入 :func:`money_decimals` 的金额输入框。
        value: 目标数值；无法转换时忽略。
    """
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return
    if box.decimals() < 8:
        box.setDecimals(8)
    box.setValue(number)


def form_row(
    form: QFormLayout,
    label: str,
    control: QWidget | QLayout,
    *,
    required: bool | None = None,
) -> FormLabel:
    """向表单追加一行「标签 + 控件」。

    Args:
        form: 目标表单。
        label: 标签文字。
        control: 行内控件（也可以是按钮/输入框组成的水平布局）。
        required: 必填状态；True 红星、False 灰星、None 不显示星号。

    Returns:
        创建的组合标签，便于后续调用 ``set_required`` 切换星号颜色。
    """
    widget = FormLabel(label, required=required, parent=form.parentWidget())
    form.addRow(widget, control)
    return widget


def style_form(form: QFormLayout) -> None:
    """统一表单间距与标签样式。"""
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(18)
    form.setVerticalSpacing(10)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
        widget = item.widget() if item is not None else None
        # 组合标签（FormLabel）自带文字样式，避免把容器也标成 FieldLabel。
        if widget is not None and isinstance(widget, QLabel):
            widget.setObjectName("FieldLabel")


def dialog_header(
    layout: QVBoxLayout,
    title: str,
    subtitle: str = "",
    parent: QWidget | None = None,
) -> None:
    """插入对话框标题与说明。"""
    heading = QLabel(title, parent)
    heading.setObjectName("DialogTitle")
    layout.addWidget(heading)
    if subtitle:
        description = QLabel(subtitle, parent)
        description.setObjectName("Muted")
        description.setWordWrap(True)
        layout.addWidget(description)


def dialog_buttons(
    layout: QVBoxLayout,
    *,
    accept_text: str,
    on_accept: Callable[[], None],
    on_reject: Callable[[], None],
    reject_text: str = "取消",
    parent: QWidget | None = None,
    danger: bool = False,
) -> None:
    """插入右对齐的取消/确认按钮行。"""
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addStretch(1)
    cancel = QPushButton(reject_text, parent)
    cancel.clicked.connect(on_reject)
    accept = QPushButton(accept_text, parent)
    accept.setObjectName("Danger" if danger else "Primary")
    accept.setDefault(True)
    accept.clicked.connect(on_accept)
    row.addWidget(cancel)
    row.addWidget(accept)
    layout.addLayout(row)


__all__ = [
    "REQUIRED_MARK",
    "Field",
    "FieldGrid",
    "FormLabel",
    "SectionLabel",
    "SwitchRow",
    "ToggleSwitch",
    "dialog_buttons",
    "dialog_header",
    "form_row",
    "money_decimals",
    "set_money_value",
    "style_form",
    "yes_no_combo",
]

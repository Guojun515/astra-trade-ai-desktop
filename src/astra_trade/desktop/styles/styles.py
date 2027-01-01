"""根据语义颜色令牌生成 QSS。

UI 业务代码不硬编码颜色；主题切换时重新应用本函数生成的样式表。
"""

from __future__ import annotations

from astra_trade.desktop.styles.assets import check_url, chevron_url, dot_url
from astra_trade.desktop.styles.chat_styles import build_chat_stylesheet
from astra_trade.desktop.styles.tokens import ThemeTokens


def _overlay_rgba(surface: str, alpha: float = 0.78) -> str:
    """把 hex 表面色转为半透明 rgba，供 Loading 遮罩盖住底层内容。"""
    digits = surface.lstrip("#")
    red, green, blue = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({red}, {green}, {blue}, {alpha})"


def build_stylesheet(tokens: ThemeTokens) -> str:
    """生成全局 QSS。"""
    check = check_url()
    dot = dot_url()
    arrow_down = chevron_url(tokens.muted)
    arrow_up = chevron_url(tokens.muted, up=True)
    numeric_font = '"JetBrains Mono", "Cascadia Mono", "Consolas", "Segoe UI", monospace'
    return f"""
/* ---------------------------------------------------------------- 基础 */
QWidget {{
    color: {tokens.text};
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 13px;
}}
QMainWindow, QDialog {{ background-color: {tokens.bg}; }}
QWidget#Page {{ background-color: {tokens.bg}; }}
QWidget#AppRoot, QWidget#RightPane {{ background-color: {tokens.bg}; }}
QWidget#PageContent {{ background-color: transparent; }}
QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background-color: transparent; }}
QToolTip {{
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
}}

/* ---------------------------------------------------------------- 文字 */
QLabel {{ background: transparent; }}
QLabel#PageTitle {{ font-size: 23px; font-weight: 700; }}
QLabel#DialogTitle {{ font-size: 19px; font-weight: 700; }}
QLabel#PageDescription {{ color: {tokens.muted}; font-size: 13px; }}
QLabel#SectionTitle {{ font-size: 14px; font-weight: 600; }}
QLabel#Muted {{ color: {tokens.muted}; font-size: 12px; }}
QLabel#FieldLabel {{ color: {tokens.muted}; font-size: 12px; font-weight: 500; }}
QLabel#FieldMark {{ color: {tokens.danger}; font-size: 12px; font-weight: 600; }}
QLabel#FieldMark[required="false"] {{ color: {tokens.muted}; }}
QLabel#Unit {{ color: {tokens.muted}; font-size: 12px; }}
QLabel#FieldHint {{ color: {tokens.muted}; font-size: 11px; }}
QLabel#FieldHint:disabled {{ color: {tokens.border_strong}; }}
QLabel#FieldError {{ color: {tokens.danger}; font-size: 11px; }}
QLabel#FormSection {{
    color: {tokens.text};
    font-size: 12px;
    font-weight: 600;
    padding: 2px 0 0 9px;
    border-left: 3px solid {tokens.accent};
    background: transparent;
}}
QLabel#SwitchTitle {{ color: {tokens.text}; font-size: 13px; font-weight: 600; }}
QLabel#KpiLabel {{ color: {tokens.muted}; font-size: 12px; font-weight: 500; }}
QLabel#KpiUnit {{ color: {tokens.muted}; font-size: 12px; font-weight: 500; padding-bottom: 3px; }}
QLabel#KpiChange {{
    border-radius: 6px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
    font-family: {numeric_font};
}}
QLabel#KpiChange[trend="up"] {{
    background-color: {tokens.up_soft};
    color: {tokens.up};
    border: 1px solid {_overlay_rgba(tokens.up, 0.25)};
}}
QLabel#KpiChange[trend="down"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border: 1px solid {_overlay_rgba(tokens.down, 0.25)};
}}
QLabel#KpiChange[trend="flat"] {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QLabel#KpiValue {{
    font-size: 26px;
    font-weight: 700;
    font-family: {numeric_font};
}}
QLabel#KpiValue[trend="up"] {{ color: {tokens.up}; }}
QLabel#KpiValue[trend="down"] {{ color: {tokens.down}; }}
QLabel#KpiHint {{ color: {tokens.muted}; font-size: 11px; }}
QLabel#SummaryValue {{
    font-size: 22px;
    font-weight: 700;
    font-family: {numeric_font};
}}
QLabel#SummaryHint {{ color: {tokens.muted}; font-size: 11px; }}
QLabel#PriceValue {{
    font-size: 32px;
    font-weight: 700;
    font-family: {numeric_font};
}}
QLabel#ChangeValue {{
    font-size: 15px;
    font-weight: 600;
    font-family: {numeric_font};
}}
QLabel#ChangeValue[trend="up"] {{ color: {tokens.up}; }}
QLabel#ChangeValue[trend="down"] {{ color: {tokens.down}; }}
QLabel#ChangeValue[trend="flat"] {{ color: {tokens.muted}; }}
QLabel#QuoteStat {{
    font-size: 17px;
    font-weight: 600;
    font-family: {numeric_font};
}}
QLabel#ChartLegend {{ color: {tokens.muted}; font-size: 12px; padding: 2px 2px 0 2px; }}
QLabel#MarketStats {{ color: {tokens.muted}; font-size: 11px; }}
QLabel#MarketTitle {{ font-size: 16px; font-weight: 700; }}
QLabel#HeaderPrice {{
    font-size: 19px;
    font-weight: 700;
    font-family: {numeric_font};
}}
QLabel#HeaderChange {{
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
    font-family: {numeric_font};
}}
QLabel#HeaderChange[trend="up"] {{
    background-color: {tokens.up_soft};
    color: {tokens.up};
    border: 1px solid {_overlay_rgba(tokens.up, 0.25)};
}}
QLabel#HeaderChange[trend="down"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border: 1px solid {_overlay_rgba(tokens.down, 0.25)};
}}
QLabel#HeaderChange[trend="flat"] {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QLabel#MarketSymbol {{ font-size: 12px; font-weight: 700; }}
QLabel#MarketPair {{ color: {tokens.muted}; font-size: 10px; }}
QLabel#MarketMeta {{ color: {tokens.muted}; font-size: 10px; }}
QLabel#MarketPrice {{
    font-family: {numeric_font};
    font-size: 12px;
    font-weight: 600;
}}
QLabel#MarketChange {{
    border-radius: 6px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 600;
    font-family: {numeric_font};
}}
QLabel#MarketChange[trend="up"] {{
    background-color: {tokens.up_soft};
    color: {tokens.up};
    border: 1px solid {_overlay_rgba(tokens.up, 0.22)};
}}
QLabel#MarketChange[trend="down"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border: 1px solid {_overlay_rgba(tokens.down, 0.22)};
}}
QLabel#MarketChange[trend="flat"] {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QLabel#Up {{ color: {tokens.up}; }}
QLabel#Down {{ color: {tokens.down}; }}
QLabel#Warning {{ color: {tokens.warning}; }}
QLabel#Danger {{ color: {tokens.danger}; }}
QLabel#ErrorBanner {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border: 1px solid {tokens.danger};
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 12px;
}}
QLabel#Chip {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#TagChip {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border: 1px solid transparent;
    border-radius: 11px;
    padding: 1px 8px;
    min-height: 16px;
    max-height: 22px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#TagChip:hover {{
    border-color: {tokens.accent};
    background-color: {tokens.elevated};
}}
QPushButton#TagChip:disabled {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QPushButton#TagChip[tone="warning"] {{
    background-color: {tokens.warning_soft};
    color: {tokens.warning};
    border-color: {tokens.warning};
}}
QLabel#Chip[tone="warning"] {{
    background-color: {tokens.elevated};
    color: {tokens.warning};
    border: 1px solid {tokens.border};
}}
QLabel#Chip[tone="ok"] {{
    background-color: {tokens.surface_alt};
    color: {tokens.down};
    border: 1px solid {tokens.border};
}}
QLabel#Chip[tone="error"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border: 1px solid {tokens.danger};
}}
QLabel#KpiIcon {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 6px;
}}

/* ---------------------------------------------------------------- 容器 */
QFrame#Card {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QFrame#SubCard {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
}}
QLabel#CardTitle {{
    color: {tokens.text};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QFrame#Sidebar {{
    background-color: {tokens.surface};
    border-right: 1px solid {tokens.border};
}}
QFrame#TopBar {{
    background-color: {tokens.surface};
    border-bottom: 1px solid {tokens.border};
}}
QFrame#SidebarStatus {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QFrame#Divider {{ background-color: {tokens.border}; border: none; }}
QFrame#HLine {{ background-color: {tokens.border}; border: none; max-height: 1px; }}
QFrame#VLine {{ background-color: {tokens.border}; border: none; max-width: 1px; }}
QFrame#SwitchRow {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QFrame#MarketRow {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    outline: none;
}}
QFrame#MarketRow:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border};
}}
QFrame#MarketRow[selected="true"] {{
    background-color: {tokens.accent_soft};
    border: none;
    border-left: 3px solid {tokens.accent};
    border-radius: 8px;
}}
QFrame#MarketRow[selected="true"] QLabel#MarketSymbol {{ color: {tokens.accent}; }}
QFrame#MasterRow {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
}}
QFrame#MasterRow:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border};
}}
QFrame#MasterRow[selected="true"] {{
    background-color: {tokens.accent_soft};
    border: none;
    border-left: 3px solid {tokens.accent};
    border-radius: 8px;
}}
QFrame#MasterRow[selected="true"] QLabel#MasterTitle {{ color: {tokens.accent}; }}
QFrame#StrategyRowCard {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QFrame#StrategyRowCard:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QFrame#StrategyRowCard[selected="true"] {{ border-color: {tokens.accent}; }}
QWidget#StrategySummaryBar {{
    background-color: {tokens.elevated};
    border: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
}}
QWidget#StrategyRowBody {{ background: transparent; border: none; }}
QLabel#StrategyRowName {{ font-size: 13px; font-weight: 700; background: transparent; }}
QLabel#StrategyRowMeta {{ color: {tokens.muted}; font-size: 11px; background: transparent; }}
QLabel#StrategyRowDecision {{ font-size: 12px; font-weight: 600; background: transparent; }}
QLabel#StrategyRowDecision[trend="up"] {{ color: {tokens.up}; }}
QLabel#StrategyRowDecision[trend="down"] {{ color: {tokens.down}; }}
QLabel#StrategyRowDecision[trend="flat"] {{ color: {tokens.muted}; }}
QLabel#StrategyRowBudget {{ font-size: 13px; font-weight: 700; background: transparent; }}
QPushButton#MiniCopy {{
    background: transparent;
    border: none;
    color: {tokens.accent};
    padding: 0 2px;
    min-height: 14px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#MiniCopy:hover {{ color: {tokens.accent_hover}; }}
QFrame#StructuredRowCard {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QFrame#StructuredRowCard:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QWidget#StructuredSummaryBar {{
    background-color: {tokens.elevated};
    border: none;
    border-bottom: 1px solid {tokens.row_line};
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
}}
QWidget#StructuredBody {{ background: transparent; border: none; }}
QLabel#StructuredColumnTitle {{
    color: {tokens.muted};
    font-size: 10px;
    font-weight: 600;
    background: transparent;
}}
QLabel#StructuredTitle {{
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}}
QLabel#MasterTitle {{ font-size: 13px; font-weight: 600; }}
QLabel#MasterMeta {{ color: {tokens.muted}; font-size: 11px; }}
QLabel#MiniChip {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 2px 8px;
    min-height: 14px;
    font-size: 10px;
    font-weight: 600;
}}
QLabel#MiniChip[tone="accent"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border: 1px solid transparent;
}}
QLabel#StructuredValue {{
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
/* 持仓浮动盈亏：红涨绿跌，与图表和 KPI 卡片保持一致。 */
QLabel#PositionPnl {{
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}}
QLabel#PositionPnl[trend="up"] {{ color: {tokens.up}; }}
QLabel#PositionPnl[trend="down"] {{ color: {tokens.down}; }}
QLabel#PositionPnl[trend="flat"] {{ color: {tokens.muted}; }}
/* 按交易对已实现盈亏：与持仓浮动盈亏同一套红涨绿跌。 */
QLabel#SymbolPnl {{
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}}
QLabel#SymbolPnl[trend="up"] {{ color: {tokens.up}; }}
QLabel#SymbolPnl[trend="down"] {{ color: {tokens.down}; }}
QLabel#SymbolPnl[trend="flat"] {{ color: {tokens.muted}; }}
QFrame#CardHeader {{
    background: transparent;
    border: none;
    border-radius: 0;
}}
QFrame#AlertBanner {{
    border-radius: 8px;
    padding: 8px 12px;
}}
QFrame#AlertBanner[tone="info"] {{
    background-color: {tokens.accent_soft};
    border: 1px solid {tokens.accent};
    color: {tokens.accent};
}}
QFrame#AlertBanner[tone="warning"] {{
    background-color: {tokens.warning_soft};
    border: 1px solid {tokens.warning};
    color: {tokens.warning};
}}
QFrame#AlertBanner[tone="danger"] {{
    background-color: {tokens.danger_soft};
    border: 1px solid {tokens.danger};
    color: {tokens.danger};
}}
QFrame#Card[tone="danger"] {{ border: 1px solid {tokens.danger}; }}
QFrame#Card[tone="danger"] QLabel#SectionTitle {{ color: {tokens.danger}; }}

/* ---------------------------------------------------------------- 导航 */
QLabel#BrandName {{ font-size: 15px; font-weight: 700; }}
QLabel#BrandTag {{ color: {tokens.muted}; font-size: 10px; }}
QLabel#NavSection {{
    color: {tokens.muted};
    font-size: 10px;
    font-weight: 600;
    padding: 0 10px;
}}
QPushButton#NavButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {tokens.muted};
    text-align: left;
    padding: 7px 10px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#NavButton:hover {{
    background-color: {tokens.surface_alt};
    color: {tokens.text};
}}
QPushButton#NavButton:checked {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border: 1px solid {_overlay_rgba(tokens.accent, 0.18)};
    font-weight: 600;
}}

/* ---------------------------------------------------------------- 状态灯 */
QFrame#StatusPill {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QLabel#StatusPillText {{ color: {tokens.muted}; font-size: 11px; }}

/* ---------------------------------------------------------------- 按钮 */
QPushButton {{
    background-color: {tokens.surface};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 6px 13px;
    min-height: 20px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QPushButton:pressed {{ background-color: {tokens.surface_alt}; }}
QPushButton:disabled {{
    color: {tokens.muted};
    background-color: {tokens.surface_alt};
    border-color: {tokens.border};
}}
QPushButton#Primary {{
    background-color: {tokens.accent};
    color: {tokens.on_accent};
    border: 1px solid {tokens.accent};
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background-color: {tokens.accent_hover};
    border-color: {tokens.accent_hover};
}}
QPushButton#Primary:pressed {{ background-color: {tokens.accent}; }}
QPushButton#Primary:disabled {{
    background-color: {tokens.border_strong};
    border-color: {tokens.border_strong};
    color: {tokens.surface};
}}
QPushButton#Danger {{
    background-color: {tokens.danger};
    color: {tokens.on_accent};
    border: 1px solid {tokens.danger};
    font-weight: 600;
}}
QPushButton#Danger:hover {{
    background-color: {tokens.danger};
    border-color: {tokens.up};
}}
QPushButton#Ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {tokens.muted};
}}
QPushButton#Ghost:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border};
    color: {tokens.text};
}}
QPushButton#Ghost[tone="danger"] {{ color: {tokens.danger}; }}
QPushButton#Ghost[tone="danger"]:hover {{
    background-color: {tokens.danger_soft};
    border-color: {tokens.danger};
    color: {tokens.danger};
}}
QPushButton#IconButton {{
    background: transparent;
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 0;
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
}}
QPushButton#IconButton:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QPushButton#CollapseToggle {{
    background: transparent;
    border: none;
    color: {tokens.muted};
    padding: 2px 6px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#CollapseToggle:hover {{ color: {tokens.accent}; }}
QPushButton#ChipToggle {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border_strong};
    border-radius: 13px;
    padding: 5px 14px;
    color: {tokens.muted};
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#ChipToggle:hover {{
    border-color: {tokens.accent};
    color: {tokens.text};
}}
QPushButton#ChipToggle:checked {{
    background-color: {tokens.accent_soft};
    border-color: {tokens.accent};
    color: {tokens.accent};
    font-weight: 600;
}}

/* ---------------------------------------------------------------- 输入 */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit, QDateEdit, QDateTimeEdit {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 20px;
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QTimeEdit, QDateEdit, QDateTimeEdit {{
    selection-background-color: {tokens.accent};
    selection-color: {tokens.on_accent};
}}
QComboBox#CompactFilter {{
    padding: 2px 26px 2px 10px;
    min-height: 22px;
    font-size: 12px;
}}
QPushButton#Primary[compact="true"] {{
    padding: 4px 12px;
    min-height: 20px;
}}
QPushButton#Ghost[compact="true"] {{
    padding: 3px 10px;
    min-height: 18px;
}}
QComboBox#CompactFilter::drop-down {{ width: 24px; }}
QComboBox {{
    combobox-popup: 0;
    padding-right: 30px;
    selection-background-color: {tokens.accent_soft};
    selection-color: {tokens.accent};
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover,
QTimeEdit:hover, QDateEdit:hover, QDateTimeEdit:hover {{
    border-color: {tokens.border_strong};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QTimeEdit:focus, QDateEdit:focus, QDateTimeEdit:focus {{
    background-color: {tokens.surface};
    border-color: {tokens.accent};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QTimeEdit:disabled, QDateEdit:disabled, QDateTimeEdit:disabled {{
    color: {tokens.muted};
    background-color: {tokens.surface_alt};
}}
QComboBox::drop-down {{
    border: none;
    width: 28px;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url({arrow_down});
    width: 11px;
    height: 11px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QTimeEdit::up-button, QDateEdit::up-button, QDateTimeEdit::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    background: transparent;
    border-left: 1px solid {tokens.border};
    border-top-right-radius: 8px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button,
QTimeEdit::down-button, QDateEdit::down-button, QDateTimeEdit::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    background: transparent;
    border-left: 1px solid {tokens.border};
    border-bottom-right-radius: 8px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QTimeEdit::up-button:hover, QDateEdit::up-button:hover, QDateTimeEdit::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover,
QTimeEdit::down-button:hover, QDateEdit::down-button:hover, QDateTimeEdit::down-button:hover {{
    background-color: {tokens.elevated};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
QTimeEdit::up-arrow, QDateEdit::up-arrow, QDateTimeEdit::up-arrow {{
    image: url({arrow_up});
    width: 9px;
    height: 9px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow,
QTimeEdit::down-arrow, QDateEdit::down-arrow, QDateTimeEdit::down-arrow {{
    image: url({arrow_down});
    width: 9px;
    height: 9px;
}}
QComboBox QAbstractItemView {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 4px;
    outline: 0;
    selection-background-color: {tokens.accent_soft};
    selection-color: {tokens.accent};
}}
QComboBoxPrivateContainer {{
    background: transparent;
    border: none;
}}
QComboBox QAbstractItemView::item {{
    min-height: 32px;
    padding: 0 10px;
    border: none;
    border-radius: 6px;
}}
QComboBox QAbstractItemView::item:hover {{
    background-color: {tokens.elevated};
    color: {tokens.text};
}}
QComboBox QAbstractItemView::item:selected {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
}}
QCheckBox, QRadioButton {{
    background: transparent;
    color: {tokens.text};
    spacing: 8px;
}}
QRadioButton#OptionCard {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 10px;
    padding: 11px 14px;
}}
QRadioButton#OptionCard:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QRadioButton#OptionCard:checked {{
    background-color: {tokens.accent_soft};
    border-color: {tokens.accent};
    color: {tokens.accent};
    font-weight: 600;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border_strong};
}}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {tokens.accent}; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background-color: {tokens.accent};
    border-color: {tokens.accent};
}}
QCheckBox::indicator:checked {{ image: url({check}); }}
QRadioButton::indicator:checked {{ image: url({dot}); }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
    background-color: {tokens.surface_alt};
    border-color: {tokens.border};
}}
QCheckBox::indicator:checked:disabled {{
    background-color: {tokens.accent};
    border-color: {tokens.accent};
    image: url({check});
}}
QRadioButton::indicator:checked:disabled {{
    background-color: {tokens.accent};
    border-color: {tokens.accent};
    image: url({dot});
}}
QTextEdit, QPlainTextEdit {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 8px;
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 12px;
    selection-background-color: {tokens.accent};
    selection-color: {tokens.on_accent};
}}
QTextEdit:disabled, QPlainTextEdit:disabled {{
    color: {tokens.muted};
    background-color: {tokens.surface_alt};
    border-color: {tokens.border};
}}

/* ---------------------------------------------------------------- 表格 */
QTableWidget, QTableView {{
    background-color: transparent;
    alternate-background-color: transparent;
    border: none;
    gridline-color: transparent;
    selection-background-color: {tokens.accent_soft};
    selection-color: {tokens.text};
    outline: 0;
}}
QTableWidget#DataTable {{ font-size: 12px; }}
QTableWidget#DataTable[compact="true"] {{ font-size: 11px; }}
QTableWidget#DataTable::item {{ padding: 4px 10px; }}
QTableWidget#DataTable[compact="true"]::item {{ padding: 3px 8px; }}
QTableWidget#DataTable[compact="true"] QHeaderView::section {{
    font-size: 11px;
    padding: 0 8px;
}}
QTableWidget::item, QTableView::item {{
    padding: 4px 10px;
    border: none;
    border-bottom: 1px solid {tokens.row_line};
}}
QTableWidget::item:hover, QTableView::item:hover {{
    background-color: {tokens.elevated};
}}
QTableWidget::item:selected, QTableView::item:selected {{
    background-color: {tokens.accent_soft};
    color: {tokens.text};
}}
QTableWidget::item:focus, QTableView::item:focus {{
    border: none;
    outline: 0;
}}
QListWidget {{
    background-color: {tokens.surface_alt};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 4px;
    outline: 0;
}}
QListWidget::item {{
    padding: 4px 8px;
    border-radius: 6px;
    color: {tokens.text};
}}
QListWidget::item:hover {{
    background-color: {tokens.elevated};
}}
QListWidget::item:selected {{
    background-color: {tokens.accent_soft};
    color: {tokens.text};
}}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background-color: transparent;
    color: #64748B;
    border: none;
    border-bottom: 1px solid {tokens.border};
    padding: 0 10px;
    font-size: 11px;
    font-weight: 600;
}}
QHeaderView::section:hover {{ color: {tokens.text}; }}
QTableCornerButton::section {{
    background-color: transparent;
    border: none;
}}

/* ---------------------------------------------------------------- 基础组件 */
QLabel#StatusBadge {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 1px 7px;
    min-height: 16px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#StatusBadge[tone="success"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border: 1px solid {_overlay_rgba(tokens.down, 0.28)};
}}
QLabel#StatusBadge[tone="warning"] {{
    background-color: {tokens.warning_soft};
    color: {tokens.warning};
    border: 1px solid {_overlay_rgba(tokens.warning, 0.28)};
}}
QLabel#StatusBadge[tone="danger"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border: 1px solid {_overlay_rgba(tokens.danger, 0.28)};
}}
QLabel#StatusBadge[tone="info"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border: 1px solid {_overlay_rgba(tokens.accent, 0.24)};
}}
QLabel#StatusBadge[tone="neutral"] {{ color: {tokens.muted}; }}
QWidget#SegmentedControl {{
    background-color: {tokens.surface_alt};
    border: none;
    border-radius: 10px;
}}
QPushButton#SegmentButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: {tokens.muted};
    padding: 3px 8px;
    min-height: 22px;
    min-width: 30px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#SegmentButton:hover {{
    background-color: {tokens.elevated};
    color: {tokens.text};
}}
QPushButton#SegmentButton:checked {{
    background-color: {tokens.surface};
    color: {tokens.accent};
    border-color: {tokens.border};
    font-weight: 700;
}}
QLabel#EmptyStateTitle {{ color: {tokens.text}; font-size: 14px; font-weight: 600; }}
QLabel#EmptyStateDescription {{ color: {tokens.muted}; font-size: 12px; }}
QPushButton#LinkButton {{
    background: transparent;
    border: none;
    color: {tokens.accent};
    padding: 2px 4px;
    min-height: 18px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#LinkButton:hover {{ color: {tokens.accent_hover}; }}
QPushButton#LinkButton[tone="danger"] {{ color: {tokens.danger}; }}
QPushButton#LinkButton[tone="danger"]:hover {{ color: {tokens.up}; }}
QPushButton#LinkButton:disabled {{ color: {tokens.muted}; }}

/* ---------------------------------------------------------------- 消息弹窗 */
QFrame#MessageCard {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 12px;
}}
QLabel#MessageIcon {{
    border-radius: 22px;
    font-size: 17px;
    font-weight: 700;
}}
QLabel#MessageIcon[tone="error"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
}}
QLabel#MessageIcon[tone="warning"] {{
    background-color: {tokens.warning_soft};
    color: {tokens.warning};
}}
QLabel#MessageIcon[tone="info"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
}}
QLabel#MessageIcon[tone="success"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.down};
}}
QLabel#MessageTitle {{ font-size: 15px; font-weight: 700; }}
QLabel#MessageBody {{ color: {tokens.text}; font-size: 13px; }}
QLabel#MessageNote {{ color: {tokens.muted}; font-size: 11px; }}
QPlainTextEdit#MessageDetail {{
    background-color: {tokens.elevated};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 8px;
    color: {tokens.text};
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 11px;
    selection-background-color: {tokens.accent};
    selection-color: {tokens.on_accent};
}}

/* ---------------------------------------------------------------- 盘口 */
QLabel#DepthHeader {{
    color: {tokens.muted};
    font-size: 11px;
    font-weight: 600;
    padding: 0 4px 4px 4px;
}}
QLabel#DepthAsk, QLabel#DepthBid {{
    background: transparent;
    font-family: {numeric_font};
    font-size: 12px;
    padding: 0 4px;
}}
QLabel#DepthLastPrice {{
    color: {tokens.text};
    font-family: {numeric_font};
    font-size: 15px;
    font-weight: 700;
    padding: 5px 0;
    border-top: 1px solid {tokens.border};
    border-bottom: 1px solid {tokens.border};
}}

/* ---------------------------------------------------------------- 动态流 */
QFrame#EventLog {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 12px;
}}
QTextEdit#EventLogView {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 6px 8px;
    color: {tokens.text};
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 12px;
    selection-background-color: {tokens.accent};
    selection-color: {tokens.on_accent};
}}

/* ---------------------------------------------------------------- 内存看板 */
QFrame#MemoryTile {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
}}
QLabel#MemoryCaption {{
    color: {tokens.muted};
    font-size: 11px;
    font-weight: 500;
}}
QLabel#MemoryValue {{
    color: {tokens.text};
    font-family: {numeric_font};
    font-size: 15px;
    font-weight: 700;
}}

/* ---------------------------------------------------------------- 标签页 */
QTabWidget {{ background: transparent; }}
QTabWidget::pane {{ border: none; background: transparent; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    background: transparent;
    color: {tokens.muted};
    padding: 9px 14px;
    margin-right: 2px;
    border: none;
    border-bottom: 2px solid transparent;
    font-weight: 500;
}}
QTabBar::tab:hover {{ color: {tokens.text}; }}
QTabBar::tab:selected {{
    color: {tokens.accent};
    border-bottom: 2px solid {tokens.accent};
    font-weight: 600;
}}

/* ---------------------------------------------------------------- 滚动条 */
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {tokens.border_strong};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{ background: {tokens.muted}; }}
QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {tokens.border_strong};
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{ background: {tokens.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
    border: none;
    background: none;
}}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* ---------------------------------------------------------------- 其他 */
QProgressBar {{
    background-color: {tokens.surface_alt};
    border: none;
    border-radius: 4px;
    color: transparent;
}}
QProgressBar::chunk {{
    background-color: {tokens.accent};
    border-radius: 4px;
}}
QMenu {{
    background-color: {tokens.elevated};
    border: 1px solid {tokens.border_strong};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 18px;
    border-radius: 6px;
    color: {tokens.text};
}}
QMenu::item:selected {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
}}
QMenu::separator {{
    height: 1px;
    background-color: {tokens.border};
    margin: 4px 8px;
}}
QSplitter::handle {{ background-color: {tokens.border}; }}

/* ---------------------------------------------------------------- V2.0 重构增强 */
QFrame#UnderlineTabs {{
    background-color: transparent;
    border-bottom: 1px solid {tokens.border};
}}
QPushButton#UnderlineTab {{
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 8px 8px 10px 8px;
    color: {tokens.muted};
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#UnderlineTab:hover {{
    color: {tokens.text};
}}
QPushButton#UnderlineTab:checked {{
    color: {tokens.accent};
    font-weight: 600;
    border-bottom: 2px solid {tokens.accent};
}}
QPushButton#NavButton:checked {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border: 1px solid {_overlay_rgba(tokens.accent, 0.18)};
}}
QLabel#BreadcrumbMuted {{
    color: {tokens.muted};
    font-size: 13px;
    font-weight: 500;
}}
QLabel#BreadcrumbCurrent {{
    color: {tokens.text};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#EnvBadge {{
    border-radius: 6px;
    padding: 0 9px;
    min-height: 24px;
    max-height: 26px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#EnvBadge[env="live"] {{
    background-color: {tokens.warning_soft};
    color: {tokens.warning};
    border: 1px solid {tokens.warning};
}}
QLabel#EnvBadge[env="demo"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border: 1px solid {tokens.accent};
}}
QFrame#ChatBubbleUser {{
    background-color: {tokens.accent};
    border-radius: 12px;
    padding: 10px 14px;
}}
QFrame#ChatBubbleUser QLabel {{
    color: {tokens.on_accent};
}}
QFrame#ChatBubbleAi {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 12px;
    padding: 10px 14px;
}}
QFrame#ChatAvatar {{
    background-color: {tokens.accent_soft};
    border: 1px solid {tokens.border};
    border-radius: 14px;
}}
QFrame#ChatToolDetail {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
}}
QFrame#ChatSuggestCard {{
    background-color: {tokens.accent_soft};
    border: 1px solid {tokens.border_strong};
    border-radius: 10px;
}}
QPushButton#ToolPill {{
    background-color: {tokens.elevated};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 12px;
    text-align: left;
}}
QPushButton#ToolPill QLabel {{
    color: {tokens.muted};
    font-size: 12px;
    background: transparent;
}}
QPushButton#ToolPill:hover {{
    border-color: {tokens.accent};
    background-color: {tokens.accent_soft};
    color: {tokens.text};
}}
QPushButton#ToolPill:hover QLabel {{ color: {tokens.text}; }}
QPushButton#AutoStatusPill {{
    background-color: {tokens.surface_alt};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 8px;
    padding: 0 10px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#AutoStatusPill:hover {{
    border-color: {tokens.accent};
    background-color: {tokens.elevated};
}}
QLabel#MetaPill, QLabel#MetaPillMono {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 7px;
    padding: 2px 8px;
    min-height: 16px;
    font-size: 11px;
    font-weight: 500;
}}
QLabel#MetaPillMono {{
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
}}
QLabel#SymbolPill {{
    background-color: {tokens.elevated};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 7px;
    padding: 2px 8px;
    min-height: 16px;
    font-size: 11px;
    font-weight: 600;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
}}
QLabel#DecisionBody {{
    color: {tokens.text};
    font-size: 13px;
    padding: 2px 2px;
    background: transparent;
}}
QFrame#DecisionFooter {{
    background: transparent;
    border: none;
    border-top: 1px solid {tokens.row_line};
}}
QPushButton#SidebarSectionToggle {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: {tokens.muted};
    font-size: 12px;
    font-weight: 600;
    padding: 2px 6px;
    text-align: left;
}}
QPushButton#SidebarSectionToggle:hover {{
    background-color: {tokens.elevated};
    color: {tokens.text};
}}

{build_chat_stylesheet(tokens)}

/* ---------------------------------------------------------------- Loading 遮罩 */
QWidget#LoadingOverlay {{
    background-color: {_overlay_rgba(tokens.surface)};
}}
QWidget#LoadingOverlay QWidget#LoadingSpinner {{
    qproperty-loadingColor: {tokens.accent};
}}
QLabel#LoadingOverlayText {{
    color: {tokens.text};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
QLabel#LoadingOverlayHint {{
    color: {tokens.muted};
    font-size: 11px;
    background: transparent;
}}
"""


__all__ = ["build_stylesheet"]

"""语义化 UI 颜色令牌。

交易约定：红涨绿跌。图表、表格与委托组件必须使用这些令牌，
禁止在业务代码里硬编码颜色，方便主题切换与统一维护。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """一套主题的全部语义颜色。

    Attributes:
        name: 主题名称（dark / light）。
        bg: 页面背景色。
        surface: 卡片/面板背景色。
        elevated: 浮层、抽屉、弹窗背景色。
        border: 分割线与边框颜色。
        text: 主文本颜色。
        muted: 次要文本颜色。
        accent: 强调色（按钮、选中态）。
        accent_hover: 强调色悬停态。
        accent_soft: 强调色浅底（选中背景、标签）。
        surface_alt: 次级表面（输入框、交替行）。
        border_strong: 强边框（悬停、分隔）。
        row_line: 表格行底线颜色。
        up: 上涨颜色（红）。
        down: 下跌颜色（绿）。
        warning: 警告状态颜色。
        warning_soft: 警告色浅底（提示横幅）。
        danger: 危险操作与错误颜色。
        danger_soft: 危险色浅底（错误横幅）。
    """

    name: str
    bg: str
    surface: str
    elevated: str
    surface_alt: str
    border: str
    border_strong: str
    row_line: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    on_accent: str
    up: str
    down: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str

    def status_color(self, status: str) -> str:
        """把进程/连接状态映射为语义颜色。"""
        mapping = {
            "ok": self.down,
            "warning": self.warning,
            "error": self.danger,
            "offline": self.muted,
        }
        return mapping.get(status, self.muted)


# 深色主题：低亮度、高对比的终端风格。
DARK_TOKENS = ThemeTokens(
    name="dark",
    bg="#0A0E14",
    surface="#11171F",
    elevated="#161E28",
    surface_alt="#0E141C",
    border="#1E2936",
    border_strong="#334155",
    row_line="#1B2430",
    text="#E6EDF3",
    muted="#8B98A9",
    accent="#3B82F6",
    accent_hover="#60A5FA",
    accent_soft="#17263D",
    on_accent="#FFFFFF",
    up="#EA3943",  # 红涨
    down="#16C784",  # 绿跌
    warning="#F5A623",
    warning_soft="#33270F",
    danger="#E5484D",
    danger_soft="#3A1D22",
)

# 浅色主题：保持同样的语义，冷灰底 + 白色卡片。
LIGHT_TOKENS = ThemeTokens(
    name="light",
    bg="#F4F6FA",
    surface="#FFFFFF",
    elevated="#F8FAFC",
    surface_alt="#F6F8FC",
    border="#E2E8F0",
    border_strong="#CBD5E1",
    row_line="#F1F5F9",
    text="#0F172A",
    muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_soft="#EFF6FF",
    on_accent="#FFFFFF",
    up="#D92D20",  # 红涨
    down="#12B76A",  # 绿跌
    warning="#DC6803",
    warning_soft="#FDF3E1",
    danger="#D92D20",
    danger_soft="#FEECEC",
)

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

    @property
    def up_soft(self) -> str:
        """上涨语义浅底色（用于柔和胶囊徽章，配合百度股市通红绿风格）。"""
        return "#2E1618" if self.name == "dark" else "#FFF0F0"

    @property
    def down_soft(self) -> str:
        """下跌语义浅底色（用于柔和胶囊徽章，配合百度股市通红绿风格）。"""
        return "#0E281B" if self.name == "dark" else "#ECF9F1"

    def trend_color(self, positive: bool | None, *, scheme: str = "cn") -> str:
        """按盘口配色约定（cn 红涨绿跌 / intl 绿涨红跌）返回涨跌主色。"""
        if positive is None:
            return self.text
        if scheme == "intl":
            return self.down if positive else self.up
        return self.up if positive else self.down


# 深色主题：Linear 暗黑极简（低噪音碳黑底、微亮石墨面、发丝级细边框、克制靛蓝强调）。
DARK_TOKENS = ThemeTokens(
    name="dark",
    bg="#090A0C",
    surface="#111215",
    elevated="#1C1E23",
    surface_alt="#16181C",
    border="#1F2127",
    border_strong="#2E313B",
    row_line="#181A1F",
    text="#F4F5F7",
    muted="#8A8F98",
    accent="#5E6AD2",
    accent_hover="#6E7BF2",
    accent_soft="#191C2E",
    on_accent="#FFFFFF",
    up="#F54645",  # 红涨（参考百度股市通暗色适配）
    down="#1AC470",  # 绿跌（参考百度股市通暗色适配）
    warning="#F59E0B",
    warning_soft="#292010",
    danger="#EF4444",
    danger_soft="#2B1518",
)

# 浅色主题：Stripe 浅色极简（极净浅冷灰画布、纯白卡片、墨蓝主字、经典靛蓝强调）。
LIGHT_TOKENS = ThemeTokens(
    name="light",
    bg="#F6F9FC",
    surface="#FFFFFF",
    elevated="#FFFFFF",
    surface_alt="#F8FAFC",
    border="#E3E8EE",
    border_strong="#CBD5E1",
    row_line="#F1F5F9",
    text="#0A2540",
    muted="#526071",
    accent="#635BFF",
    accent_hover="#5248E5",
    accent_soft="#F1F0FF",
    on_accent="#FFFFFF",
    up="#EC3434",  # 红涨（参考百度股市通）
    down="#00A854",  # 绿跌（参考百度股市通）
    warning="#B54708",
    warning_soft="#FFFAEB",
    danger="#D92D20",
    danger_soft="#FEF3F2",
)

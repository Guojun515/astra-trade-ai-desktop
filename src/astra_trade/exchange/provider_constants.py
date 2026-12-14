"""Exchange provider constants."""

LIVE_MODE = "live"
DEMO_MODE = "demo"
MODE_LABELS: dict[str, str] = {LIVE_MODE: "实盘", DEMO_MODE: "模拟"}
WILDCARD_EXCHANGE = "*"

__all__ = ["DEMO_MODE", "LIVE_MODE", "MODE_LABELS", "WILDCARD_EXCHANGE"]

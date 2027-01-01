"""ORM 模型汇总注册模块：集中导入全部实体供 Alembic 与测试发现。"""

from __future__ import annotations

from astra_trade.backend.infra.db.base import Base
from astra_trade.backend.modules.agent.models.entity import (
    AgentDecision,
    AgentExecution,
    AgentPrompt,
    AgentToolCall,
    ChatAction,
    ChatAttachment,
    ChatDataset,
    ChatExport,
    ChatMemory,
    ChatMessage,
    ChatSession,
    FactorReport,
    GateConfigRow,
    MarketSignal,
    ReportRunRow,
    ReportTaskRow,
    SetupConfigRow,
    SignalOutcome,
    SkillPackage,
    ToolGrant,
    ToolSource,
)
from astra_trade.backend.modules.exchange.models.entity import (
    ACCOUNT_TYPES,
    IMPLEMENTED_ACCOUNT_TYPES,
    AccountLeverage,
    ExchangeAccount,
    ExchangeCashFlow,
    ExchangeInfo,
)
from astra_trade.backend.modules.intel.models.entity import (
    IntelFetchLog,
    IntelSentimentItem,
    IntelSentimentMetric,
    IntelSentimentSnapshot,
    IntelTriggerLog,
    SentimentSource,
)
from astra_trade.backend.modules.llm.models.entity import (
    AgentConfig,
    AIModel,
    AIProvider,
    AITaskBinding,
)
from astra_trade.backend.modules.market.models.entity import MarketDerivativeMetric, MarketKline
from astra_trade.backend.modules.system.models.entity import ConfigChangeLog, SysConfig
from astra_trade.backend.modules.trading.models.entity import (
    RiskConfigRow,
    RiskRecord,
    RiskSymbolOverride,
    StrategyDirectConfig,
    StrategyExecution,
    StrategyGridConfig,
    StrategyInfo,
    TradeAccountSnapshot,
    TradeEvent,
    TradeFill,
    TradeOrder,
    TradePosition,
    TradingProfileRow,
)


def load_models() -> None:
    """导入全部 ORM 实体模块（导入即完成 ``Base.metadata`` 注册）。"""
    _ = Base.metadata


__all__ = [
    "ACCOUNT_TYPES",
    "IMPLEMENTED_ACCOUNT_TYPES",
    "AIModel",
    "AIProvider",
    "AITaskBinding",
    "AccountLeverage",
    "AgentConfig",
    "AgentDecision",
    "AgentExecution",
    "AgentPrompt",
    "AgentToolCall",
    "Base",
    "ChatAction",
    "ChatAttachment",
    "ChatDataset",
    "ChatExport",
    "ChatMemory",
    "ChatMessage",
    "ChatSession",
    "ConfigChangeLog",
    "ExchangeAccount",
    "ExchangeCashFlow",
    "ExchangeInfo",
    "FactorReport",
    "GateConfigRow",
    "IntelFetchLog",
    "IntelSentimentItem",
    "IntelSentimentMetric",
    "IntelSentimentSnapshot",
    "IntelTriggerLog",
    "MarketDerivativeMetric",
    "MarketKline",
    "MarketSignal",
    "ReportRunRow",
    "ReportTaskRow",
    "RiskConfigRow",
    "RiskRecord",
    "RiskSymbolOverride",
    "SentimentSource",
    "SetupConfigRow",
    "SignalOutcome",
    "SkillPackage",
    "StrategyDirectConfig",
    "StrategyExecution",
    "StrategyGridConfig",
    "StrategyInfo",
    "SysConfig",
    "ToolGrant",
    "ToolSource",
    "TradeAccountSnapshot",
    "TradeEvent",
    "TradeFill",
    "TradeOrder",
    "TradePosition",
    "TradingProfileRow",
    "load_models",
]

"""Desktop view package."""

from .agent_config import _AGENT_PROMPTS, AgentConfigPage
from .agent_sentiment_tab import AgentSentimentTab

__all__ = [
    "_AGENT_PROMPTS",
    "AgentConfigPage",
    "AgentSentimentTab",
]

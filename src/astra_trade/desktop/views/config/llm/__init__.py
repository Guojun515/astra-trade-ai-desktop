"""Desktop view package."""

from .ai import AiPage
from .ai_model_dialog import AIModelDialog
from .ai_model_logs_dialog import AIModelLogsDialog
from .ai_provider_dialog import AIProviderDialog
from .llm import LlmPage

__all__ = [
    "AIModelDialog",
    "AIModelLogsDialog",
    "AIProviderDialog",
    "AiPage",
    "LlmPage",
]

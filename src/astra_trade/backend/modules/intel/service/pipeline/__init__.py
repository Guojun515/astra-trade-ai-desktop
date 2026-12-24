"""舆情清洗、两级打标、态势总结与综合聚合流水线。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.service.pipeline.aggregator import (
        SentimentAggregator as SentimentAggregator,
    )
    from astra_trade.backend.modules.intel.service.pipeline.aggregator import (
        news_time_decay_weight as news_time_decay_weight,
    )
    from astra_trade.backend.modules.intel.service.pipeline.llm_tagger import LlmTagger as LlmTagger
    from astra_trade.backend.modules.intel.service.pipeline.narrative import (
        NarrativeGenerator as NarrativeGenerator,
    )
    from astra_trade.backend.modules.intel.service.pipeline.narrative import (
        compute_data_fingerprint as compute_data_fingerprint,
    )
    from astra_trade.backend.modules.intel.service.pipeline.normalizer import (
        clean_html_text as clean_html_text,
    )
    from astra_trade.backend.modules.intel.service.pipeline.normalizer import (
        compute_content_hash as compute_content_hash,
    )
    from astra_trade.backend.modules.intel.service.pipeline.normalizer import (
        normalize_news_item as normalize_news_item,
    )
    from astra_trade.backend.modules.intel.service.pipeline.rule_tagger import (
        extract_symbols as extract_symbols,
    )
    from astra_trade.backend.modules.intel.service.pipeline.rule_tagger import (
        rule_tag_item as rule_tag_item,
    )

_EXPORT_MODULES: dict[str, str] = {
    "LlmTagger": "astra_trade.backend.modules.intel.service.pipeline.llm_tagger",
    "NarrativeGenerator": "astra_trade.backend.modules.intel.service.pipeline.narrative",
    "SentimentAggregator": "astra_trade.backend.modules.intel.service.pipeline.aggregator",
    "clean_html_text": "astra_trade.backend.modules.intel.service.pipeline.normalizer",
    "compute_content_hash": "astra_trade.backend.modules.intel.service.pipeline.normalizer",
    "compute_data_fingerprint": "astra_trade.backend.modules.intel.service.pipeline.narrative",
    "extract_symbols": "astra_trade.backend.modules.intel.service.pipeline.rule_tagger",
    "news_time_decay_weight": "astra_trade.backend.modules.intel.service.pipeline.aggregator",
    "normalize_news_item": "astra_trade.backend.modules.intel.service.pipeline.normalizer",
    "rule_tag_item": "astra_trade.backend.modules.intel.service.pipeline.rule_tagger",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "LlmTagger",
    "NarrativeGenerator",
    "SentimentAggregator",
    "clean_html_text",
    "compute_content_hash",
    "compute_data_fingerprint",
    "extract_symbols",
    "news_time_decay_weight",
    "normalize_news_item",
    "rule_tag_item",
]

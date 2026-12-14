"""舆情清洗、两级打标、态势总结与综合聚合流水线。"""

from __future__ import annotations

from astra_trade.apps.intel.pipeline.aggregator import SentimentAggregator, news_time_decay_weight
from astra_trade.apps.intel.pipeline.llm_tagger import LlmTagger
from astra_trade.apps.intel.pipeline.narrative import NarrativeGenerator, compute_data_fingerprint
from astra_trade.apps.intel.pipeline.normalizer import (
    clean_html_text,
    compute_content_hash,
    normalize_news_item,
)
from astra_trade.apps.intel.pipeline.rule_tagger import extract_symbols, rule_tag_item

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

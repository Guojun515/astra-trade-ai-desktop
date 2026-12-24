"""可插拔因子提供者协议（FeatureProvider）与注册中心（FeatureRegistry）。

内置 ``talib`` / ``structure`` / ``crypto`` 插件与后续接入的开源或自定义因子库
实现同一协议，并支持启动期依赖声明校验与按需懒加载。
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Iterable, Sequence
from typing import Any, Protocol

import numpy as np
import structlog
from numpy.typing import NDArray

from astra_trade.backend.modules.market.engine.features.bundle import (
    DataBundle,
    normalize_timeframe,
)
from astra_trade.backend.modules.market.engine.features.vector import FeatureSpec, FeatureVector

logger = structlog.get_logger(__name__)


class FeatureProvider(Protocol):
    """因子插件统一协议。"""

    namespace: str
    version: str

    def specs(self, timeframes: Sequence[str]) -> list[FeatureSpec]:
        """声明当前插件在指定周期集合上提供的全部因子规格。"""
        ...

    def compute(self, bundle: DataBundle) -> dict[str, Any]:
        """实盘/单步截面计算：仅返回最新已收盘 K 线上的特征值。"""
        ...

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """回测/因子评估计算：返回对齐到 ``base_timeframe`` 时间轴的数值序列。"""
        ...


class FeatureRegistry:
    """管理全部已注册因子插件、依赖校验与统一计算入口。"""

    def __init__(self, providers: Sequence[FeatureProvider] = ()) -> None:
        """初始化注册中心并按顺序注册给定插件。"""
        self._providers: dict[str, FeatureProvider] = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider: FeatureProvider) -> None:
        """注册一个因子插件；同命名空间重复注册会覆盖旧版本。"""
        ns = provider.namespace.strip().lower()
        if not ns:
            raise ValueError("FeatureProvider.namespace 不能为空")
        self._providers[ns] = provider

    def unregister(self, namespace: str) -> None:
        """移除指定命名空间的插件。"""
        self._providers.pop(namespace.strip().lower(), None)

    def providers(self) -> list[FeatureProvider]:
        """返回已注册的插件列表（保持注册顺序）。"""
        return list(self._providers.values())

    def provider_versions(self) -> dict[str, str]:
        """返回 ``{namespace: version}`` 字典，用于信号落库留痕与可复现。"""
        return {ns: provider.version for ns, provider in self._providers.items()}

    def all_specs(self, timeframes: Sequence[str]) -> list[FeatureSpec]:
        """汇总全部插件在指定周期上声明的因子规格。"""
        norm_tfs = tuple(dict.fromkeys(normalize_timeframe(tf) for tf in timeframes))
        result: list[FeatureSpec] = []
        for provider in self._providers.values():
            result.extend(provider.specs(norm_tfs))
        return result

    def default_digest_keys(self, timeframes: Sequence[str]) -> list[str]:
        """返回声明 ``digest_default=True`` 的精简摘要白名单键。"""
        return [spec.key for spec in self.all_specs(timeframes) if spec.digest_default]

    def validate_requirements(
        self,
        required_features: Iterable[str],
        timeframes: Sequence[str],
    ) -> list[str]:
        """校验给定需求键集合是否全部由当前已注册插件提供，返回缺失键列表。"""
        available = {spec.key for spec in self.all_specs(timeframes)}
        return sorted(key for key in required_features if key not in available)

    def compute(self, bundle: DataBundle) -> FeatureVector:
        """按注册顺序运行全部插件并合并为统一 FeatureVector。"""
        merged: dict[str, Any] = {}
        for provider in self._providers.values():
            out = provider.compute(bundle)
            merged.update(out)
        return FeatureVector(
            symbol=bundle.symbol,
            as_of_ms=bundle.as_of_ms,
            values=merged,
            provider_versions=self.provider_versions(),
        )

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """运行全部插件的向量化序列计算，供离线回测与 IC 评估使用。"""
        norm_base = normalize_timeframe(base_timeframe)
        merged: dict[str, NDArray[np.float64]] = {}
        for provider in self._providers.values():
            out = provider.compute_series(bundle, base_timeframe=norm_base)
            merged.update(out)
        return merged

    def load_optional_providers(self) -> list[str]:
        """按需检测可选第三方因子插件（缺依赖时静默跳过，不影响核心运行）。"""
        loaded: list[str] = []
        # 阶段 D 扩展点：若存在可选 alpha158 插件且环境已安装 pandas，则自动挂载。
        if importlib.util.find_spec("pandas") is not None and (
            importlib.util.find_spec(
                "astra_trade.backend.modules.market.engine.features.providers.alpha158"
            )
            is not None
        ):
            try:
                alpha158 = importlib.import_module(
                    "astra_trade.backend.modules.market.engine.features.providers.alpha158"
                )
                provider = alpha158.Alpha158Provider()
                self.register(provider)
                loaded.append(provider.namespace)
            except Exception as exc:
                logger.warning(
                    "features.optional_provider_load_failed", name="alpha158", error=str(exc)
                )
        return loaded


__all__ = ["FeatureProvider", "FeatureRegistry"]

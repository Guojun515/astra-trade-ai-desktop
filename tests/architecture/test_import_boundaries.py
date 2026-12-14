"""基于 AST 的模块依赖边界门禁测试。

模拟 Java Maven 多模块依赖约束：
1. ``libs.*`` 不得反向依赖 ``apps.*``；
2. ``apps.<A>`` 不得横向依赖 ``apps.<B>``；
3. 各层严格遵守单向依赖矩阵（如 ``desktop`` 不可触碰 ``storage`` / ``llm`` / ``exchange`` / ``trading``）。
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "astra_trade"

# 每个模块（形如 ``libs.common`` 或 ``apps.worker``）允许依赖的内部模块集合。
ALLOWED_DEPS: dict[str, set[str]] = {
    "libs.common": set(),
    "libs.domain": {"libs.common"},
    "libs.storage": {"libs.common", "libs.domain", "libs.llm"},
    "libs.llm": {"libs.common", "libs.domain"},
    "libs.prompts": {"libs.common", "libs.domain"},
    # 交易引擎基础库群（exchange / market / strategy / trading）协同完成行情、策略与风控执行。
    "libs.exchange": {"libs.common", "libs.domain", "libs.storage", "libs.market", "libs.trading"},
    "libs.market": {"libs.common", "libs.domain", "libs.storage", "libs.exchange", "libs.strategy"},
    "libs.strategy": {"libs.common", "libs.domain", "libs.storage", "libs.market", "libs.trading"},
    "libs.trading": {
        "libs.common",
        "libs.domain",
        "libs.storage",
        "libs.exchange",
        "libs.market",
        "libs.strategy",
    },
    "apps.launcher": {"libs.common", "libs.domain", "libs.storage"},
    "apps.supervisor": {
        "libs.common",
        "libs.domain",
        "libs.storage",
        "libs.llm",
        "libs.prompts",
    },
    "apps.worker": {
        "libs.common",
        "libs.domain",
        "libs.storage",
        "libs.exchange",
        "libs.market",
        "libs.strategy",
        "libs.trading",
    },
    "apps.agent": {
        "libs.common",
        "libs.domain",
        "libs.storage",
        "libs.llm",
        "libs.prompts",
    },
    "apps.intel": {
        "libs.common",
        "libs.domain",
        "libs.storage",
        "libs.llm",
        "libs.prompts",
    },
    "apps.desktop": {"libs.common", "libs.domain"},
}

# 明确记录的过渡期/启动入口例外，随对应重构任务完成逐项清零。
TRANSITIONAL_ALLOWLIST: dict[str, set[str]] = {
    # launcher 仅作为本地桌面启动器拉起 desktop 界面与启动页。
    "apps.launcher": {"apps.desktop"},
    # T05 将工具协议下沉至 libs.common.tools 后移除。
    "apps.worker": {"apps.agent"},
    # T06 将提示词迁入 libs.prompts 后移除。
    "apps.desktop": {"apps.agent"},
}


def _module_bucket(rel_parts: tuple[str, ...]) -> str | None:
    """将文件路径映射到 ``libs.<pkg>`` 或 ``apps.<pkg>``。"""
    if len(rel_parts) >= 2 and rel_parts[0] in {"libs", "apps"}:
        return f"{rel_parts[0]}.{rel_parts[1]}"
    return None


def _target_bucket(module_name: str) -> str | None:
    """从 ``astra_trade.<layer>.<pkg>...`` 提取目标所属桶。"""
    if not module_name.startswith("astra_trade."):
        return None
    parts = module_name.split(".")[1:]
    return _module_bucket(tuple(parts))


def _iter_imported_modules(file_path: Path) -> list[tuple[int, str]]:
    """使用 AST 提取文件内全部 ``astra_trade.*`` 导入目标。"""
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("astra_trade."):
                    imports.append((node.lineno, alias.name))
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("astra_trade.")
        ):
            imports.append((node.lineno, node.module))
    return imports


def test_module_import_boundaries() -> None:
    """校验所有源码文件严格遵守 libs/ 与 apps/ 依赖矩阵。"""
    violations: list[str] = []

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(SRC_ROOT)
        if rel.parts[:3] == ("libs", "storage", "migrations"):
            # Alembic 迁移脚本只做表结构变更，不纳入业务依赖检查。
            continue
        source_bucket = _module_bucket(rel.parts)
        if source_bucket is None:
            continue

        allowed = ALLOWED_DEPS.get(source_bucket, set()) | TRANSITIONAL_ALLOWLIST.get(
            source_bucket, set()
        )
        for lineno, target_mod in _iter_imported_modules(py_file):
            target_bucket = _target_bucket(target_mod)
            if target_bucket is None or target_bucket == source_bucket:
                continue
            if target_bucket not in allowed:
                violations.append(
                    f"{rel.as_posix()}:{lineno} [{source_bucket}] 禁止依赖 [{target_bucket}] ({target_mod})"
                )

    assert not violations, "发现跨层/跨进程违规依赖:\n" + "\n".join(violations)


def test_dynamic_ai_task_registration() -> None:
    """验证 AI 任务注册表支持动态追加且返回副本。"""
    from astra_trade.libs.domain.ai_tasks import (
        AI_TASK_CODES,
        get_ai_task_codes,
        get_ai_task_labels,
        register_ai_task,
    )

    assert set(AI_TASK_CODES) <= set(get_ai_task_codes())
    register_ai_task("demo_test_task", "测试动态任务")
    try:
        assert "demo_test_task" in get_ai_task_codes()
        assert get_ai_task_labels()["demo_test_task"] == "测试动态任务"
    finally:
        from astra_trade.libs.domain import ai_tasks as mod

        mod._TASK_REGISTRY.pop("demo_test_task", None)

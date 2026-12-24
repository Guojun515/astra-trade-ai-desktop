"""基于 AST 的新架构依赖边界门禁测试（双进程 + 模块化单体）。

覆盖《双进程与模块化重构计划》§3.5 全部规则：

1. ``common/`` 不依赖任何其他内部包；
2. ``desktop/`` 仅允许依赖 ``common/``（严禁 import ``backend/``）；
3. ``launcher/`` 仅允许依赖 ``common/`` 与 ``desktop/``；
4. ``backend/infra/`` 仅允许依赖 ``common/``；
5. 模块间只能依赖其他模块的 ``service/``（或 ``infra/ports/``、``adapters/`` 包门面、``models/dto/``），
   禁直挖 ``repository/``、``models/entity/``、``job/``、``api/``、``adapters/<vendor>/`` 等非门面角色；
6. 内置工具集中在 ``modules/agent/tools/``，业务模块严禁 import ``agent/tools``；
7. ``api/``、``service/``、``adapters/`` 禁 ``import sqlalchemy``；``api/`` 与 ``adapters/`` 禁 import ``models/entity``；
   ``repository/`` 禁引入外部 HTTP/WS 客户端；``common/contracts/`` 与 ``backend/infra/ports/`` 禁互收；
8. ``backend/`` 内跨包 import 只能指向包门面（同一包内文件互引不受限）；
9. 模块间依赖单向分层（system/llm → exchange → market → trading → intel → agent），禁止反向依赖与模块环。
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "astra_trade"

# 模块分层：下标越大越靠上层，上层可调用下层，反向禁止。
MODULE_LAYERS = {
    "system": 0,
    "llm": 0,
    "exchange": 1,
    "market": 2,
    "trading": 3,
    "intel": 4,
    "agent": 5,
}

# 角色目录名（规则 5/7）：用于识别模块内的各类角色包。
ROLE_DIRS = {
    "api",
    "service",
    "repository",
    "models",
    "adapters",
    "engine",
    "job",
    "tools",
    "common",
    "prompts",
    "workflow",
}
# 支持嵌套角色目录的子域（如 agent/auto/service、agent/chat/job）。
NESTED_ROLE_PARENTS = {"auto", "chat"}
# 规则 7：repository/ 禁引入的外部 HTTP/WS 客户端。
REPOSITORY_FORBIDDEN_CLIENTS = {
    "aiohttp",
    "httpx",
    "requests",
    "urllib3",
    "websocket",
    "websockets",
}
# 业务模块：禁止建 tools/、禁止 import modules/agent/tools/（规则 6）。
BUSINESS_MODULES = {"market", "trading", "intel", "system", "exchange", "llm"}

# 规则 4 的唯一豁免：ORM 元数据注册表按设计汇总全部模块的 entity，
# 供 Alembic autogenerate 使用；它不含任何业务逻辑（计划 §4 明确由
# ``backend/infra/db/model_registry.py`` 取代旧的模型汇总入口）。
INFRA_ENTITY_REGISTRY_EXEMPT = {"backend/infra/db/model_registry.py"}

# API 薄门面运行时可导入的模块白名单（其余实现导入必须放在 TYPE_CHECKING 分支）。
_FACADE_ALLOWED_IMPORTS = {"__future__", "importlib", "typing"}


def _bucket(rel: tuple[str, ...]) -> str | None:
    """将相对路径归类到顶层边界桶。"""
    if not rel:
        return None
    if rel[0] in {"common", "desktop", "launcher"}:
        return rel[0]
    if len(rel) >= 2 and rel[0] == "backend":
        if rel[1] == "infra":
            return "backend.infra"
        if rel[1] == "modules" and len(rel) >= 3:
            return f"module:{rel[2]}"
        return "backend"
    return None


def _module_of(parts: tuple[str, ...]) -> str | None:
    """返回 ``backend/modules/<模块名>`` 中的模块名。"""
    if len(parts) >= 4 and parts[0] == "backend" and parts[1] == "modules":
        return parts[2]
    return None


def _role_of(parts: tuple[str, ...]) -> str | None:
    """返回 ``backend/modules/<模块>/<角色>`` 中的角色名（支持 auto/chat 嵌套角色）。"""
    if len(parts) >= 4 and parts[0] == "backend" and parts[1] == "modules":
        raw = parts[3]
        if raw in NESTED_ROLE_PARENTS and len(parts) >= 5 and parts[4] in ROLE_DIRS:
            return parts[4]
        return raw
    return None


def _sub_of(parts: tuple[str, ...]) -> str | None:
    """返回角色目录下的子包名（如 ``models.dto``、``adapters.htx``）。"""
    if len(parts) < 5 or parts[0] != "backend" or parts[1] != "modules":
        return None
    if parts[3] in NESTED_ROLE_PARENTS and len(parts) >= 6:
        return parts[5]
    return parts[4]


def _cross_target_allowed(target_role: str | None, target_sub: str | None) -> bool:
    """规则 5：跨模块仅允许依赖 ``service/``、``adapters/`` 门面与 ``models/dto/``。"""
    if target_role == "service":
        return True
    if target_role == "adapters":
        return target_sub is None
    if target_role == "models":
        return target_sub == "dto"
    return False


def _is_package_dir(path: Path) -> bool:
    """判断路径是否为带 ``__init__.py`` 的包目录。"""
    return path.is_dir() and (path / "__init__.py").exists()


def _resolve(module: str) -> tuple[Path | None, Path | None]:
    """解析内部模块路径，返回 (包目录, 模块文件)。"""
    parts = module.split(".")[1:]
    if not parts:
        return (None, None)
    base = SRC_ROOT.joinpath(*parts)
    if _is_package_dir(base):
        return (base, None)
    file_path = base.with_suffix(".py")
    if file_path.exists():
        return (base.parent, file_path)
    return (None, None)


def _imports(tree: ast.AST, rel_parts: tuple[str, ...] = ()) -> list[tuple[int, str]]:
    """提取文件内全部导入的模块名；相对导入按当前文件包路径解析为绝对模块名。"""
    result: list[tuple[int, str]] = []
    package_parts: list[str] = []
    if rel_parts:
        package_parts = ["astra_trade", *rel_parts[:-1]]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                result.append((node.lineno, node.module))
            elif node.level > 0:
                # 相对导入：level=1 表示当前包，逐级向上去掉后缀。
                base = package_parts[: len(package_parts) - (node.level - 1)]
                suffix = node.module.split(".") if node.module else []
                if base:
                    result.append((node.lineno, ".".join(base + suffix)))
    return result


def _allowed_target(source_bucket: str, target_bucket: str) -> bool:
    """判断给定源/目标桶之间的依赖是否合法（规则 1-4）。"""
    if source_bucket == target_bucket:
        return True
    if source_bucket == "common":
        return False
    if source_bucket == "desktop":
        return target_bucket == "common"
    if source_bucket == "launcher":
        return target_bucket in {"common", "desktop"}
    if source_bucket == "backend.infra":
        return target_bucket == "common"
    if source_bucket.startswith("module:"):
        return target_bucket in {"common", "backend.infra"} or target_bucket.startswith("module:")
    if source_bucket == "backend":
        return True
    return True


def test_module_import_boundaries() -> None:
    """校验所有源码文件遵守新架构边界矩阵（规则 1-4）。"""
    violations: list[str] = []

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        if "__pycache__" in py_file.parts or "migrations" in py_file.parts:
            continue
        rel_parts = py_file.relative_to(SRC_ROOT).parts
        rel_posix = "/".join(rel_parts)
        source_bucket = _bucket(rel_parts)
        if source_bucket is None:
            continue
        if rel_posix in INFRA_ENTITY_REGISTRY_EXEMPT:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        for lineno, module in _imports(tree, rel_parts):
            if not module.startswith("astra_trade."):
                continue
            target_parts = tuple(module.split(".")[1:])
            target_bucket = _bucket(target_parts)
            if target_bucket is None or target_bucket == source_bucket:
                continue
            if not _allowed_target(source_bucket, target_bucket):
                violations.append(
                    f"{rel_posix}:{lineno} [{source_bucket}] 禁止依赖 [{target_bucket}] ({module})"
                )

    assert not violations, "发现架构边界违规:\n" + "\n".join(violations)


def test_tool_ownership_boundaries() -> None:
    """内置工具只属于 agent 模块，业务模块严禁 import（规则 6）。"""
    violations: list[str] = []

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        if "__pycache__" in py_file.parts or "migrations" in py_file.parts:
            continue
        rel_parts = py_file.relative_to(SRC_ROOT).parts
        rel_posix = "/".join(rel_parts)
        source_module = _module_of(rel_parts)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        for lineno, module in _imports(tree, rel_parts):
            if not module.startswith("astra_trade."):
                continue
            if module.startswith("astra_trade.backend.modules.agent.tools") and (
                source_module in BUSINESS_MODULES
            ):
                violations.append(f"{rel_posix}:{lineno} 业务模块禁止依赖 agent/tools ({module})")

    assert not violations, "发现工具归属违规:\n" + "\n".join(violations)


def test_layering_rules() -> None:
    """校验模块间角色限制与单向分层（规则 5、8、9）。"""
    violations: list[str] = []
    edges: dict[str, set[str]] = defaultdict(set)

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        if "__pycache__" in py_file.parts or "migrations" in py_file.parts:
            continue
        rel_parts = py_file.relative_to(SRC_ROOT).parts
        rel_posix = "/".join(rel_parts)
        source_module = _module_of(rel_parts)
        source_role = _role_of(rel_parts)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        for lineno, module in _imports(tree, rel_parts):
            if not module.startswith("astra_trade."):
                root = module.split(".")[0]
                # 规则 7：service/api/adapters/job 禁 import sqlalchemy
                if source_role in {"service", "api", "adapters", "job"} and root == "sqlalchemy":
                    violations.append(f"{rel_posix}:{lineno} 禁止 import sqlalchemy ({module})")
                # 规则 7：engine 为纯算法层，禁引入数据库或外部网络客户端
                if source_role == "engine" and (
                    root == "sqlalchemy" or root in REPOSITORY_FORBIDDEN_CLIENTS
                ):
                    violations.append(
                        f"{rel_posix}:{lineno} engine 禁止引入 DB/网络依赖 ({module})"
                    )
                # 规则 7：repository 禁引入外部 HTTP/WS 客户端
                if source_role == "repository" and root in REPOSITORY_FORBIDDEN_CLIENTS:
                    violations.append(
                        f"{rel_posix}:{lineno} repository 禁止引入外部网络客户端 ({module})"
                    )
                continue

            target_parts = tuple(module.split(".")[1:])
            target_module = _module_of(target_parts)
            target_role = _role_of(target_parts)
            target_sub = _sub_of(target_parts)

            # 规则 7：api/ 与 adapters/ 禁 import models/entity
            if source_role in {"api", "adapters"} and ".models.entity" in module:
                violations.append(f"{rel_posix}:{lineno} 禁止 import models/entity ({module})")

            # §3.1 / 规则 5：api 只调 service，禁止直接依赖 repository
            if source_role == "api" and target_role == "repository":
                violations.append(f"{rel_posix}:{lineno} api 禁止直接依赖 repository ({module})")

            # 规则 8：backend 内跨包 import 只能指向包门面
            if module.startswith("astra_trade.backend"):
                package_dir, module_file = _resolve(module)
                if module_file is not None:
                    package_parts = package_dir.relative_to(SRC_ROOT).parts if package_dir else ()
                    same_package = (
                        bool(package_parts) and rel_parts[: len(package_parts)] == package_parts
                    )
                    if not same_package:
                        violations.append(f"{rel_posix}:{lineno} -> {module}（跨包须走包门面）")

            # 规则 5 / 9：跨模块依赖的角色限制与单向分层
            if target_module and source_module and target_module != source_module:
                edges[source_module].add(target_module)
                if MODULE_LAYERS[target_module] > MODULE_LAYERS[source_module]:
                    violations.append(
                        f"{rel_posix}:{lineno} {source_module} -> {target_module}（反向依赖）"
                    )
                if not _cross_target_allowed(target_role, target_sub):
                    violations.append(
                        f"{rel_posix}:{lineno} -> {module}（禁直挖其他模块非门面角色）"
                    )

    # 规则 9：模块级环依赖
    for source, targets in edges.items():
        for target in targets:
            if source in edges.get(target, set()):
                violations.append(f"{source} <-> {target}（模块环依赖）")

    assert not violations, "发现分层违规:\n" + "\n".join(violations)


def test_contracts_and_ports_are_mutually_exclusive() -> None:
    """规则 7：common/contracts 与 backend/infra/ports 禁止互相导入。"""
    violations: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        if "__pycache__" in py_file.parts or "migrations" in py_file.parts:
            continue
        rel_parts = py_file.relative_to(SRC_ROOT).parts
        in_contracts = rel_parts[:2] == ("common", "contracts")
        in_ports = rel_parts[:3] == ("backend", "infra", "ports")
        if not (in_contracts or in_ports):
            continue
        rel_posix = "/".join(rel_parts)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for lineno, module in _imports(tree, rel_parts):
            if in_contracts and module.startswith("astra_trade.backend.infra.ports"):
                violations.append(f"{rel_posix}:{lineno} contracts 禁止依赖 ports ({module})")
            if in_ports and module.startswith("astra_trade.common.contracts"):
                violations.append(f"{rel_posix}:{lineno} ports 禁止依赖 contracts ({module})")
    assert not violations, "发现契约/端口互收违规:\n" + "\n".join(violations)


def test_service_facades_do_not_leak_infrastructure_symbols() -> None:
    """Service 包门面只导出业务符号：禁止导出仓储类、私有符号或下层仓储/任务模块。"""
    violations: list[str] = []
    for facade in sorted(SRC_ROOT.rglob("service/__init__.py")):
        rel_parts = facade.relative_to(SRC_ROOT).parts
        rel_posix = "/".join(rel_parts)
        tree = ast.parse(facade.read_text(encoding="utf-8"), filename=str(facade))
        for lineno, module in _imports(tree, rel_parts):
            if not module.startswith("astra_trade."):
                continue
            if ".repository" in module or ".job" in module:
                violations.append(
                    f"{rel_posix}:{lineno} service 门面禁止引用仓储/任务模块 ({module})"
                )
        for node in tree.body:
            if not isinstance(node, ast.Assign | ast.AnnAssign):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
                continue
            value = node.value
            if not isinstance(value, ast.List | ast.Tuple):
                continue
            for element in value.elts:
                if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
                    continue
                name = element.value
                if name.startswith("_") or name.endswith("Repository"):
                    violations.append(f"{rel_posix}:{node.lineno} 门面不得导出 {name}")
    assert not violations, "发现门面导出违规:\n" + "\n".join(violations)


def _assigned_name(node: ast.Assign | ast.AnnAssign) -> str | None:
    """返回赋值语句的第一个 Name 目标名。"""
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    for target in targets:
        if isinstance(target, ast.Name):
            return target.id
    return None


def _api_facade_violations(facade: Path, rel_parts: tuple[str, ...]) -> list[str]:
    """检查单个 api/__init__.py 是否只包含懒加载门面结构。"""
    rel_posix = "/".join(rel_parts)
    tree = ast.parse(facade.read_text(encoding="utf-8"), filename=str(facade))
    violations: list[str] = []
    lazy_exports: set[str] = set()
    all_exports: set[str] = set()
    has_getattr = False

    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # 模块 docstring
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _FACADE_ALLOWED_IMPORTS:
                    violations.append(
                        f"{rel_posix}:{node.lineno} api 门面只允许导入 importlib/typing ({alias.name})"
                    )
            continue
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level != 0 or module not in _FACADE_ALLOWED_IMPORTS:
                violations.append(
                    f"{rel_posix}:{node.lineno} api 门面运行时禁止直接导入 {module or '.'}"
                )
            continue
        if isinstance(node, ast.If):
            test = node.test
            if not (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"):
                violations.append(f"{rel_posix}:{node.lineno} api 门面禁止包含条件逻辑")
                continue
            for child in node.body:
                if not isinstance(child, ast.ImportFrom):
                    violations.append(
                        f"{rel_posix}:{getattr(child, 'lineno', node.lineno)} "
                        "api 门面 TYPE_CHECKING 分支只允许导入"
                    )
            continue
        if isinstance(node, ast.Assign | ast.AnnAssign):
            name = _assigned_name(node)
            if name not in {"_EXPORT_MODULES", "__all__"}:
                violations.append(
                    f"{rel_posix}:{node.lineno} api 门面只允许声明 __all__/_EXPORT_MODULES"
                )
                continue
            value = node.value
            if name == "__all__" and isinstance(value, ast.List | ast.Tuple):
                for element in value.elts:
                    if isinstance(element, ast.Constant) and isinstance(element.value, str):
                        all_exports.add(element.value)
            elif name == "_EXPORT_MODULES" and isinstance(value, ast.Dict):
                for key in value.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        lazy_exports.add(key.value)
            continue
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                violations.append(
                    f"{rel_posix}:{node.lineno} api 门面禁止定义路由处理函数 {node.name}"
                )
            elif node.name != "__getattr__":
                violations.append(f"{rel_posix}:{node.lineno} api 门面只允许定义 __getattr__")
            else:
                has_getattr = True
            continue
        if isinstance(node, ast.AsyncFunctionDef):
            violations.append(f"{rel_posix}:{node.lineno} api 门面禁止定义异步函数 {node.name}")
            continue
        if isinstance(node, ast.ClassDef):
            violations.append(f"{rel_posix}:{node.lineno} api 门面禁止定义类 {node.name}")
            continue
        violations.append(
            f"{rel_posix}:{node.lineno} api 门面禁止包含实现语句 {type(node).__name__}"
        )

    if not lazy_exports:
        violations.append(f"{rel_posix} api 门面缺少 _EXPORT_MODULES 懒加载映射")
    if not has_getattr:
        violations.append(f"{rel_posix} api 门面缺少 __getattr__ 懒加载入口")
    if not all_exports:
        violations.append(f"{rel_posix} api 门面缺少 __all__")
    for name in sorted(all_exports - lazy_exports):
        violations.append(f"{rel_posix} __all__ 中的 {name} 未在 _EXPORT_MODULES 中登记")
    return violations


def test_api_facades_are_thin_lazy_reexports() -> None:
    """API 包门面只做懒加载重导出，禁止在 __init__.py 内直接实现路由。"""
    violations: list[str] = []
    for facade in sorted((SRC_ROOT / "backend" / "modules").rglob("api/__init__.py")):
        rel_parts = facade.relative_to(SRC_ROOT).parts
        violations.extend(_api_facade_violations(facade, rel_parts))
    assert not violations, "发现 API 门面违规:\n" + "\n".join(violations)


def test_relative_import_resolution() -> None:
    """相对导入能被解析为绝对模块名，避免绕过依赖规则。"""
    tree = ast.parse("from ..repository import Something\nfrom .bus import EventHub\n")
    resolved = [
        module for _, module in _imports(tree, ("backend", "modules", "x", "service", "a.py"))
    ]
    assert resolved == [
        "astra_trade.backend.modules.x.repository",
        "astra_trade.backend.modules.x.service.bus",
    ]


def test_nested_role_recognition() -> None:
    """嵌套模块布局（auto/chat）中的角色目录能被门禁正确识别。"""
    agent_auto_service = ("backend", "modules", "agent", "auto", "service", "agent_runtime.py")
    agent_auto_job = ("backend", "modules", "agent", "auto", "job", "bar_scheduler.py")
    agent_chat_service = ("backend", "modules", "agent", "chat", "service", "chat_service.py")
    intel_api = ("backend", "modules", "intel", "api", "__init__.py")
    assert _role_of(agent_auto_service) == "service"
    assert _role_of(agent_auto_job) == "job"
    assert _role_of(agent_chat_service) == "service"
    assert _role_of(intel_api) == "api"
    assert _sub_of(("backend", "modules", "market", "models", "dto", "__init__.py")) == "dto"
    assert _sub_of(("backend", "modules", "exchange", "adapters", "htx", "__init__.py")) == "htx"


def test_dynamic_ai_task_registration() -> None:
    """验证 AI 任务注册表支持动态追加且返回副本。"""
    from astra_trade.common.domain.ai_tasks import (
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
        from astra_trade.common.domain import ai_tasks as mod

        mod._TASK_REGISTRY.pop("demo_test_task", None)

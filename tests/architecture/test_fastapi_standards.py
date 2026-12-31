"""FastAPI 工程规范 AST 防回退守卫（棘轮模式：存量白名单只减不增）。

规则覆盖（对应后端 FastAPI 全量规范化计划）：
1. 禁止新增旧工厂闭包 ``build_*_router(ctx, app)``；
2. 禁止 ``api/`` 层直接导入 ``infra.db`` / ``repository`` / ``sqlalchemy``；
3. 禁止新增直接使用 ``HTTPException`` 的 API 文件；
4. 禁止新增缺少 ``response_model`` 或接收裸 ``dict`` 请求体的 HTTP 端点；
5. 禁止新增 ``# mypy: disable-error-code`` 屏蔽指令。
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2] / "src" / "astra_trade" / "backend"
API_ROOT = BACKEND_ROOT / "modules"

# ---------- 存量白名单（每完成一个规范化阶段，从这里移除对应条目） ----------

LEGACY_FACTORY_ROUTER_FILES: frozenset[str] = frozenset(
    {
        "modules/agent/api/auto.py",
        "modules/agent/api/chat.py",
        "modules/agent/api/prompts.py",
        "modules/exchange/api/accounts.py",
        "modules/exchange/api/exchanges.py",
        "modules/exchange/api/leverage.py",
        "modules/intel/api/news.py",
        "modules/intel/api/sentiment.py",
        "modules/intel/api/sources.py",
        "modules/market/api/derivatives.py",
        "modules/market/api/quotes.py",
        "modules/market/api/tickers.py",
        "modules/market/api/websocket.py",
        "modules/system/api/websocket.py",
        "modules/trading/api/risk.py",
    }
)

LEGACY_HTTP_EXCEPTION_FILES: frozenset[str] = frozenset(
    {
        "modules/agent/api/auto.py",
        "modules/agent/api/chat.py",
        "modules/agent/api/prompts.py",
        "modules/exchange/api/accounts.py",
        "modules/exchange/api/exchanges.py",
        "modules/exchange/api/leverage.py",
        "modules/market/api/quotes.py",
        "modules/market/api/tickers.py",
        "modules/market/api/utils/runtime.py",
        "modules/trading/api/dashboard.py",
        "modules/trading/api/orders.py",
        "modules/trading/api/risk.py",
        "modules/trading/api/strategies.py",
    }
)

LEGACY_API_INFRA_DB_FILES: frozenset[str] = frozenset()

LEGACY_MYPY_DISABLE_FILES: frozenset[str] = frozenset(
    {
        "modules/agent/api/chat.py",
        "modules/agent/auto/service/agent_api_service.py",
        "modules/agent/auto/service/context_builder.py",
        "modules/agent/auto/service/decision_executor.py",
        "modules/agent/auto/service/reverse_probe.py",
        "modules/exchange/api/accounts.py",
        "modules/exchange/api/exchanges.py",
        "modules/exchange/api/leverage.py",
        "modules/market/api/derivatives.py",
        "modules/market/api/quotes.py",
        "modules/market/api/tickers.py",
        "modules/trading/api/risk.py",
        "modules/trading/service/query_service.py",
    }
)

LEGACY_MISSING_RESPONSE_MODEL_COUNTS: dict[str, int] = {
    "modules/agent/api/auto.py": 11,
    "modules/agent/api/chat.py": 28,
    "modules/agent/api/prompts.py": 4,
    "modules/agent/api/tools.py": 8,
    "modules/exchange/api/accounts.py": 9,
    "modules/exchange/api/exchanges.py": 7,
    "modules/exchange/api/leverage.py": 3,
    "modules/intel/api/news.py": 2,
    "modules/intel/api/sentiment.py": 2,
    "modules/intel/api/sources.py": 2,
    "modules/market/api/derivatives.py": 1,
    "modules/market/api/quotes.py": 2,
    "modules/market/api/tickers.py": 1,
    "modules/trading/api/dashboard.py": 1,
    "modules/trading/api/orders.py": 8,
    "modules/trading/api/risk.py": 12,
    "modules/trading/api/strategies.py": 5,
}

LEGACY_RAW_DICT_BODY_COUNTS: dict[str, int] = {
    "modules/agent/api/auto.py": 2,
    "modules/agent/api/chat.py": 13,
    "modules/agent/api/prompts.py": 2,
    "modules/agent/api/tools.py": 2,
    "modules/exchange/api/accounts.py": 4,
    "modules/exchange/api/exchanges.py": 2,
    "modules/exchange/api/leverage.py": 2,
    "modules/intel/api/sources.py": 1,
    "modules/trading/api/risk.py": 5,
}


def _iter_backend_files() -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for path in sorted(BACKEND_ROOT.rglob("*.py")):
        rel = path.relative_to(BACKEND_ROOT).as_posix()
        if "migrations/" in rel:
            continue
        items.append((rel, path.read_text(encoding="utf-8", errors="replace")))
    return items


def _iter_api_files() -> list[tuple[str, str]]:
    return [
        (rel, text)
        for rel, text in _iter_backend_files()
        if "/api/" in rel and not rel.endswith("/__init__.py")
    ]


def test_no_new_factory_routers() -> None:
    """禁止新增旧式 ``build_*_router(ctx, app)`` 工厂函数。"""
    found: set[str] = set()
    for rel, text in _iter_api_files():
        if "def build_" in text and "router(" in text:
            found.add(rel)
    added = sorted(found - LEGACY_FACTORY_ROUTER_FILES)
    assert not added, f"新增了旧式工厂路由文件（请改用静态 APIRouter + Depends）: {added}"


def test_no_new_http_exception_in_api() -> None:
    """禁止 API 层新增直接使用 ``HTTPException``，统一使用 ``AppError`` 子类。"""
    found: set[str] = set()
    for rel, text in _iter_api_files():
        if "HTTPException" in text:
            found.add(rel)
    added = sorted(found - LEGACY_HTTP_EXCEPTION_FILES)
    assert not added, f"新增了直接抛 HTTPException 的 API 文件: {added}"


def test_no_new_infra_db_imports_in_api() -> None:
    """禁止 API 层直连 ``infra.db`` / ``repository`` / ``sqlalchemy``。"""
    found: set[str] = set()
    for rel, text in _iter_api_files():
        tree = ast.parse(text, filename=rel)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (
                    "infra.db" in node.module
                    or "repository" in node.module
                    or "sqlalchemy" in node.module
                )
            ):
                found.add(rel)
    added = sorted(found - LEGACY_API_INFRA_DB_FILES)
    assert not added, f"API 层新增了越层数据库导入: {added}"


def test_no_new_mypy_disable_error_code() -> None:
    """禁止后端源码新增 ``# mypy: disable-error-code`` 规则屏蔽。"""
    found: set[str] = set()
    for rel, text in _iter_backend_files():
        if "mypy: disable-error-code" in text:
            found.add(rel)
    added = sorted(found - LEGACY_MYPY_DISABLE_FILES)
    assert not added, f"新增了 mypy 规则屏蔽指令: {added}"


def test_no_new_missing_response_model_or_raw_dict_body() -> None:
    """禁止新增缺少 ``response_model`` 或接收裸 ``dict`` 请求体的 HTTP 端点。"""
    missing_resp: dict[str, int] = {}
    raw_body: dict[str, int] = {}
    for rel, text in _iter_api_files():
        tree = ast.parse(text, filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr in {"get", "post", "put", "delete", "patch"}
                ):
                    continue
                kw_names = {kw.arg for kw in dec.keywords}
                if "response_model" not in kw_names:
                    missing_resp[rel] = missing_resp.get(rel, 0) + 1
                for arg in node.args.args:
                    ann = ast.unparse(arg.annotation) if arg.annotation else ""
                    if ann == "dict" or ann.startswith("dict["):
                        raw_body[rel] = raw_body.get(rel, 0) + 1

    resp_regressions = {
        k: (v, LEGACY_MISSING_RESPONSE_MODEL_COUNTS.get(k, 0))
        for k, v in missing_resp.items()
        if v > LEGACY_MISSING_RESPONSE_MODEL_COUNTS.get(k, 0)
    }
    body_regressions = {
        k: (v, LEGACY_RAW_DICT_BODY_COUNTS.get(k, 0))
        for k, v in raw_body.items()
        if v > LEGACY_RAW_DICT_BODY_COUNTS.get(k, 0)
    }
    assert not resp_regressions, f"新增了缺少 response_model 的端点: {resp_regressions}"
    assert not body_regressions, f"新增了接收裸 dict 请求体的端点: {body_regressions}"

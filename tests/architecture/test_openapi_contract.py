"""OpenAPI 契约完整性与类型安全快照测试（供后续 0.3.1 前端 TS 类型生成消费）。"""

from __future__ import annotations

from typing import Any

from astra_trade.backend.app import create_app
from astra_trade.common.contracts.system import BackendStatusDTO, RuntimeStatusDTO

_TOKEN = "openapi-contract-token"
_HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch"})


class _FakeManager:
    """仅用于生成 OpenAPI schema 的最小后台替身。"""

    def set_listener(self, listener: Any) -> None:
        self.listener = listener

    async def start_all(self) -> None:
        pass

    async def stop_all(self) -> None:
        pass

    def status(self) -> BackendStatusDTO:
        return BackendStatusDTO(
            pid=1,
            version="contract",
            state="healthy",
            started_at_ms=1000,
            runtimes=(RuntimeStatusDTO(name="worker", state="running", started_at_ms=1000),),
        )

    def job_statuses(self) -> list[dict[str, Any]]:
        return []


def _build_openapi() -> dict[str, Any]:
    app = create_app(_FakeManager(), _TOKEN, start_runtime=False)
    return app.openapi()


def test_openapi_schema_builds_with_all_http_operations() -> None:
    """OpenAPI 文档须无错生成，且覆盖全部 151 个 HTTP 操作与强类型 schema。"""
    spec = _build_openapi()
    assert spec.get("openapi", "").startswith("3.")
    paths = spec.get("paths")
    assert isinstance(paths, dict) and paths

    operations: list[tuple[str, str, dict[str, Any]]] = []
    for path, item in sorted(paths.items()):
        for method, op in sorted(item.items()):
            if method in _HTTP_METHODS and isinstance(op, dict):
                operations.append((path, method, op))

    assert len(operations) == 151

    operation_ids: set[str] = set()
    missing_response_schema: list[str] = []
    empty_json_request_body: list[str] = []

    for path, method, op in operations:
        op_id = op.get("operationId")
        assert op_id, f"缺少 operationId: {method.upper()} {path}"
        assert op_id not in operation_ids, f"重复 operationId: {op_id}"
        operation_ids.add(op_id)

        resp_200 = op.get("responses", {}).get("200", {})
        json_resp = resp_200.get("content", {}).get("application/json", {})
        resp_schema = json_resp.get("schema")
        # 仅导出文件下载接口返回 FileResponse / 非 JSON 内容，其余必须声明 JSON schema
        if "content" in resp_200 and json_resp and not resp_schema:
            missing_response_schema.append(f"{method.upper()} {path}")

        req_body = op.get("requestBody", {})
        json_req = req_body.get("content", {}).get("application/json", {})
        if json_req:
            req_schema = json_req.get("schema")
            # 拒绝裸 dict（additionalProperties=true 且无 properties/$ref）
            if (
                not isinstance(req_schema, dict)
                or not req_schema
                or (
                    req_schema.get("type") == "object"
                    and "$ref" not in req_schema
                    and not req_schema.get("properties")
                    and req_schema.get("additionalProperties") is True
                )
            ):
                empty_json_request_body.append(f"{method.upper()} {path}")

    assert not missing_response_schema, (
        f"存在缺少 200 JSON schema 的端点: {missing_response_schema}"
    )
    assert not empty_json_request_body, (
        f"存在裸 dict/空 schema 的 JSON 请求体: {empty_json_request_body}"
    )
    assert spec.get("components", {}).get("schemas"), "OpenAPI components.schemas 不应为空"

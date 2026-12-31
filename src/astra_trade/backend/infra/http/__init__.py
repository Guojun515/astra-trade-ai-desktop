"""FastAPI 横切 HTTP 基础设施门面。"""

from astra_trade.backend.infra.http.auth import (
    AuthProvider,
    TokenAuthProvider,
    require_auth,
    verify_ws_token,
)
from astra_trade.backend.infra.http.dependencies import (
    get_agent_runtime,
    get_app_settings,
    get_manager,
    get_optional_agent_runtime,
    get_trading_runtime,
)
from astra_trade.backend.infra.http.errors import (
    AppError,
    BadRequestError,
    ConflictError,
    ExchangeError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    UnauthorizedError,
)
from astra_trade.backend.infra.http.handlers import register_exception_handlers
from astra_trade.backend.infra.http.middleware import attach_http_middlewares
from astra_trade.backend.infra.http.responses import (
    ErrorResponse,
    HealthResponse,
    OkResponse,
    PageParams,
    PageResult,
)

__all__ = [
    "AppError",
    "AuthProvider",
    "BadRequestError",
    "ConflictError",
    "ErrorResponse",
    "ExchangeError",
    "ForbiddenError",
    "HealthResponse",
    "NotFoundError",
    "OkResponse",
    "PageParams",
    "PageResult",
    "ServiceUnavailableError",
    "TokenAuthProvider",
    "UnauthorizedError",
    "attach_http_middlewares",
    "get_agent_runtime",
    "get_app_settings",
    "get_manager",
    "get_optional_agent_runtime",
    "get_trading_runtime",
    "register_exception_handlers",
    "require_auth",
    "verify_ws_token",
]

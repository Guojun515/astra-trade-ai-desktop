"""Alembic 迁移运行环境（异步版）。

职责：
1. 从项目配置读取数据库连接串；
2. 绑定 ORM 元数据，支持自动生成迁移；
3. 使用 SQLite batch 模式执行表结构变更。
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.common.config import get_settings
from astra_trade.common.utils.paths import ensure_runtime_dirs

# Alembic 配置对象，对应 alembic.ini。
config = context.config

# 按 alembic.ini 的配置初始化日志。
# 应用进程内迁移（storage.migrate）会设置 configure_logger=False，
# 避免 fileConfig 重置 root handlers、覆盖 Supervisor 的 structlog 输出。
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

# 读取项目配置，并确保数据库目录存在。
settings = get_settings()
ensure_runtime_dirs()

# 用项目自己的 database_url 覆盖 ini 中的占位连接串。
config.set_main_option("sqlalchemy.url", settings.database_url)

# 自动生成迁移时对比的元数据。
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连接数据库。"""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite 修改表结构需要 batch 模式（重建表）。
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """在同步连接上执行迁移（由异步连接包装调用）。"""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite 的 ALTER TABLE 能力有限，统一使用 batch 模式。
        render_as_batch=True,
        # 检测列类型变化，避免类型漂移未被发现。
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """创建异步引擎并通过同步桥接执行迁移。"""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """在线模式：连接真实数据库执行迁移。"""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

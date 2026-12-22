"""Alembic 迁移的编程式入口。

打包后迁移脚本位于 ``astra_trade/backend/infra/db/migrations``，
因此不能依赖当前工作目录，统一从项目根目录计算路径。
"""

from __future__ import annotations

from alembic import command
from alembic.config import Config

from astra_trade.common.utils.paths import ensure_runtime_dirs, resource_root


def alembic_config() -> Config:
    """构建指向包内迁移目录的 Alembic 配置。"""
    root = resource_root()
    config = Config(str(root / "alembic.ini"))
    # 应用内迁移不重配日志：alembic 的 fileConfig 会替换 root handlers，
    # 导致 Supervisor 之后的日志既不进控制台也不进 astra_trade.log。
    config.attributes["configure_logger"] = False
    # 显式覆盖 script_location，避免工作目录不同导致找不到迁移。
    config.set_main_option(
        "script_location",
        str(root / "src" / "astra_trade" / "backend" / "infra" / "db" / "migrations"),
    )
    return config


def upgrade(revision: str = "head") -> None:
    """升级数据库到指定版本（默认最新）。

    Args:
        revision: 目标 Alembic 版本，默认 ``head``。
    """
    ensure_runtime_dirs()
    command.upgrade(alembic_config(), revision)


def downgrade(revision: str = "-1") -> None:
    """回退数据库一个版本（或指定版本）。

    Args:
        revision: Alembic 目标版本，默认回退一个版本。
    """
    ensure_runtime_dirs()
    command.downgrade(alembic_config(), revision)

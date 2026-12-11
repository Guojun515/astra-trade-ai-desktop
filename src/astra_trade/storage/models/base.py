"""SQLAlchemy 声明式基类与统一命名规范。

统一命名约束后，迁移脚本、索引名、外键名都可预测，
便于排查问题与后续维护。
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# 约束命名模板：索引、唯一约束、检查约束、外键、主键。
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """所有 ORM 模型的基类，元数据使用统一命名规范。"""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

"""B4 孤儿策略状态对账 CLI 脚本（默认 ``--dry-run``，传 ``--apply`` 才写入数据库）。"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.modules.trading.service.strategy_reconcile import (
    reconcile_orphan_stopped_strategies,
)


async def _main() -> int:
    parser = argparse.ArgumentParser(description="扫描并补写 stopped 孤儿策略缺失的离场事件")
    parser.add_argument(
        "--db",
        default="data/astra_trade.db",
        help="SQLite 数据库路径（默认 data/astra_trade.db）",
    )
    parser.add_argument("--account-id", type=int, default=None, help="仅处理指定账户 ID")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际写入补写事件；不传则仅 dry-run 输出检查结果",
    )
    args = parser.parse_args()

    db_path = Path(args.db).resolve()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        items = await reconcile_orphan_stopped_strategies(
            factory,
            account_id=args.account_id,
            apply=bool(args.apply),
        )
    finally:
        await engine.dispose()

    print(
        json.dumps(
            {
                "mode": "apply" if args.apply else "dry-run",
                "db": str(db_path),
                "orphan_count": len(items),
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))

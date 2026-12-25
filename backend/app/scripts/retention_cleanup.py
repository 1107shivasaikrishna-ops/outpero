"""DPDP data retention cleanup job (run daily via cron / scheduled task)."""
from __future__ import annotations

import asyncio
import json

from app.db.session import AsyncSessionLocal
from app.services.crm_service import apply_retention_cleanup


async def main() -> None:
    async with AsyncSessionLocal() as db:
        result = await apply_retention_cleanup(db)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

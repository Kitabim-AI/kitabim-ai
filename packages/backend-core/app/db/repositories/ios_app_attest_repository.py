"""Repository for Apple App Attest device public keys and assertion counters."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import IosAppAttestKey


class IosAppAttestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, key_id: str) -> Optional[IosAppAttestKey]:
        res = await self.session.execute(
            select(IosAppAttestKey).where(IosAppAttestKey.key_id == key_id)
        )
        return res.scalar_one_or_none()

    async def get_active(self, key_id: str) -> Optional[IosAppAttestKey]:
        res = await self.session.execute(
            select(IosAppAttestKey).where(
                IosAppAttestKey.key_id == key_id,
                IosAppAttestKey.is_revoked.is_(False),
            )
        )
        return res.scalar_one_or_none()

    async def register_key(
        self,
        *,
        key_id: str,
        public_key_pem: str,
        environment: str,
        app_id: str,
        sign_count: int = 0,
    ) -> IosAppAttestKey:
        now = datetime.now(timezone.utc)
        existing = await self.get(key_id)
        if existing is not None:
            existing.public_key_pem = public_key_pem
            existing.environment = environment
            existing.app_id = app_id
            existing.sign_count = sign_count
            existing.is_revoked = False
            existing.last_asserted_at = now
            await self.session.flush()
            return existing

        record = IosAppAttestKey(
            key_id=key_id,
            public_key_pem=public_key_pem,
            sign_count=sign_count,
            environment=environment,
            app_id=app_id,
            is_revoked=False,
            created_at=now,
            last_asserted_at=now,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def advance_sign_count(
        self, key_id: str, *, previous_count: int, new_count: int
    ) -> bool:
        """Atomically advance sign_count only if it matches previous_count (prevents race replays)."""
        now = datetime.now(timezone.utc)
        res = await self.session.execute(
            update(IosAppAttestKey)
            .where(
                IosAppAttestKey.key_id == key_id,
                IosAppAttestKey.is_revoked.is_(False),
                IosAppAttestKey.sign_count == previous_count,
            )
            .values(sign_count=new_count, last_asserted_at=now)
        )
        return bool(res.rowcount and res.rowcount > 0)

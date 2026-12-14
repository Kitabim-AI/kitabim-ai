"""System configuration repository with SQLAlchemy"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import SystemConfig
from app.db.repositories.base_repository import BaseRepository
from app.services.cache_service import cache_service
from app.core.config import settings


class SystemConfigsRepository(BaseRepository[SystemConfig]):
    """Repository for system configurations"""

    def __init__(self, session: AsyncSession):
        super().__init__(session, SystemConfig)

    async def get_value(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get config value by key with cache"""
        cache_key = f"config:{key}"
        try:
            cached_value = await cache_service.get(cache_key)
        except Exception:
            cached_value = None
        if cached_value is not None:
            return cached_value

        config = await self.get(key)
        raw_val = getattr(config, "value", None) if config else None
        value = raw_val if isinstance(raw_val, str) else default

        if value is not None:
            try:
                await cache_service.set(
                    cache_key, value, ttl=settings.cache_ttl_system_config
                )
            except Exception:
                pass

        return value

    async def set_value(
        self, key: str, value: str, description: Optional[str] = None
    ) -> SystemConfig:
        """Set config value, creating it if it doesn't exist"""
        config = await self.get(key)
        if config:
            config.value = value
            if description:
                config.description = description
            await self.session.commit()
            await self.session.refresh(config)
            await cache_service.delete(f"config:{key}")
        else:
            config = await self.create(key=key, value=value, description=description)
            await self.session.commit()
            await self.session.refresh(config)
            await cache_service.delete(f"config:{key}")

        if key == "sys_log_level" and value:
            import logging

            level = getattr(logging, value.upper(), logging.INFO)
            logging.getLogger().setLevel(level)

        if key == "sys_library_spotlight_categories":
            await cache_service.bump_namespace_version("books:list")

        return config


def get_system_configs_repository(session: AsyncSession) -> SystemConfigsRepository:
    """Factory function for dependency injection"""
    return SystemConfigsRepository(session)

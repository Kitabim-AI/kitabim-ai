import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

BACKEND_DIR = str(Path(__file__).resolve().parents[3])
BACKEND_CORE_DIR = str(
    Path(__file__).resolve().parents[5] / "packages" / "backend-core"
)


def setup_paths():
    for m in list(sys.modules.keys()):
        if m == "api" or m.startswith("api."):
            del sys.modules[m]
    for p in [BACKEND_CORE_DIR, BACKEND_DIR]:
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)


@pytest.mark.asyncio
async def test_list_all_users_includes_oauth_provider():
    setup_paths()
    from api.endpoints import users_router
    from app.models.user import User, UserRole

    now = datetime.now(timezone.utc)
    admin = User(
        id="u-1",
        email="admin@kitabim.ai",
        display_name="Admin",
        role=UserRole.ADMIN,
        provider="google",
        provider_id="g-1",
        created_at=now,
        updated_at=now,
        is_active=True,
    )
    fb_reader = User(
        id="u-2",
        email="reader@facebook.placeholder",
        display_name="Reader FB",
        role=UserRole.READER,
        provider="facebook",
        provider_id="fb-2",
        created_at=now,
        updated_at=now,
        is_active=True,
    )

    with patch.object(
        users_router, "list_users", AsyncMock(return_value=([admin, fb_reader], 2))
    ):
        res = await users_router.list_all_users(
            page=1,
            page_size=20,
            role=None,
            status=None,
            search=None,
            current_user=admin,
            session=AsyncMock(),
        )

    assert res["total"] == 2
    assert res["users"][0].provider == "google"
    assert res["users"][1].provider == "facebook"

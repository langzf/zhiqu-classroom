"""Shared API fixture scoped to a rolled-back PostgreSQL transaction."""
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from infrastructure.persistence.models import User
from interfaces.api import deps, register_routers
from shared.exceptions import register_exception_handlers


@pytest_asyncio.fixture
async def api():
    url = os.environ.get("ZQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires ZQ_TEST_DATABASE_URL")
    engine = create_async_engine(url)
    app = FastAPI()
    register_routers(app)
    register_exception_handlers(app)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint",
                                    expire_on_commit=False) as db:
                a, b, admin = [str(uuid4()) for _ in range(3)]
                db.add_all([User(id=a, role="student"), User(id=b, role="student"), User(id=admin, role="admin")])
                await db.flush()
                actor = SimpleNamespace(sub=a, role="student")
                app.dependency_overrides[deps._get_current_user] = lambda: actor
                app.dependency_overrides[deps.get_db] = lambda: db
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://test/api/v1/") as client:
                    yield client, db, actor, b, admin
            await outer.rollback()
    finally:
        await engine.dispose()

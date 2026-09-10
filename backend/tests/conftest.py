import os
from collections.abc import Generator

import pytest


# This must be set before importing app.core.database or app.main during test
# collection. StaticPool keeps the in-memory schema shared across sessions.
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

from app.core.database import Base, engine  # noqa: E402
from app.models import chat, document, task  # noqa: E402,F401


@pytest.fixture(scope="session", autouse=True)
def isolated_test_database() -> Generator[None, None, None]:
    Base.metadata.create_all(bind=engine)
    try:
        yield
    finally:
        Base.metadata.drop_all(bind=engine)

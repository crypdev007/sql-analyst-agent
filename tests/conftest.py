from pathlib import Path

import pytest

from sqlagent.db import ReadOnlyDatabase
from sqlagent.seed import build


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("data") / "shop.db", n_orders=400)


@pytest.fixture
def db(db_path) -> ReadOnlyDatabase:
    return ReadOnlyDatabase(db_path, max_rows=50, timeout_s=1.0)

import pathlib
import sys
import pytest
from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import web_server


@pytest.fixture(scope="session")
def db():
    return web_server.db


@pytest.fixture(scope="session")
def client():
    return TestClient(web_server.app)

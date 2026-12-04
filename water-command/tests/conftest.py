import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="wc-test-")
os.environ["DB_PATH"] = str(Path(_tmp) / "test.db")
os.environ.setdefault("DATA_PACK_DIR", str(ROOT.parent / "Data_Pack"))
os.environ["LOG_LEVEL"] = "WARNING"


@pytest.fixture()
def fresh():
    """Baseline-loaded platform with no faults; returns helpers."""
    from app.fusion import engine
    from app.ingest import loaders
    engine.FAULTS.update(roles_down=set(), model_service_down=False, db_unavailable=False)
    loaders.load_baseline(reset=True)  # wipes all tables incl. pinned clock, cases and audit
    return loaders, engine


def by_dma(snap):
    return {it["dma_id"]: it for it in snap["items"]}


@pytest.fixture()
def client(fresh):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c

"""Shared fixtures. Tests run offline: the model is a scripted fake, the tool server is the REAL MCP server."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

# isolate state BEFORE importing the package
_tmp = tempfile.mkdtemp(prefix="novaops-test-")
os.environ["NOVAOPS_STATE_DIR"] = _tmp
os.environ["NOVAOPS_DB_PATH"] = str(Path(_tmp) / "novaops.sqlite")
os.environ["NOVAOPS_CHECKPOINT_PATH"] = str(Path(_tmp) / "checkpoints.sqlite")
os.environ["NOVAOPS_RUNS_DIR"] = str(Path(_tmp) / "runs")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novaops import db  # noqa: E402


@pytest.fixture()
def fresh_db():
    db.reseed()
    yield


@pytest.fixture(scope="session")
def tools():
    db.reseed()
    from novaops.mcp_client import McpToolClient
    c = McpToolClient()
    yield c
    c.close()

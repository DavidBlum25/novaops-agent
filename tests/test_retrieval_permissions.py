"""The manager_playbook boundary is enforced at the RETRIEVAL layer: restricted chunks are never scored,
returned or sent to the model — and the same predicate fails closed for unknown callers."""
import pytest

from novaops import db
from novaops.retrieval import Caller, Index, allowed, resolve_caller

RESTRICTED = "documents/manager_playbook/"


@pytest.fixture(scope="module")
def index():
    return Index()


@pytest.fixture(scope="module")
def conn():
    db.reseed()
    return db.connect()


def test_audience_metadata_preserved_at_ingest(index):
    assert index.docs["documents/manager_playbook/promotion.md"]["audience"] == "manager"
    assert index.docs["documents/handbook/making-a-career.md"]["audience"] == "all"
    assert index.docs["documents/policies/equipment_policy.md"]["audience"] is None  # no label = unrestricted


def test_caller_resolution_uses_database_not_group(conn):
    yael = resolve_caller(conn, "E018")   # UG_REGULAR but manages people
    maya = resolve_caller(conn, "E001")   # UG_REGULAR, manages nobody
    sara = resolve_caller(conn, "E004")   # UG_HR, manages people
    assert yael.group == "UG_REGULAR" and yael.is_manager
    assert maya.group == "UG_REGULAR" and not maya.is_manager
    assert sara.is_manager
    assert resolve_caller(conn, "E999") is None


@pytest.mark.parametrize("query", [
    "how do I get promoted path for a CSM", "manager's guide giving feedback first 90 days", "promotion readiness six months",
    "coaching one on ones onboarding new hire", "performance review calibration",
])
def test_non_manager_never_receives_restricted_chunks(index, conn, query):
    maya = resolve_caller(conn, "E001")
    hits, withheld = index.search(query, maya, k=10)
    assert hits, "should still answer from allowed documents"
    assert not any(h.doc_path.startswith(RESTRICTED) for h in hits)
    assert "manager_playbook" in withheld


def test_manager_can_read_playbook(index, conn):
    yael = resolve_caller(conn, "E018")
    hits, withheld = index.search("promotion readiness six months", yael, k=10)
    assert any(h.doc_path.startswith(RESTRICTED) for h in hits)
    assert withheld == []


def test_unknown_caller_fails_closed(index):
    hits, _ = index.search("equipment policy personal laptop", None, k=5)
    assert hits == []
    assert not allowed("manager", None) and not allowed(None, None)
    assert not allowed("some-new-audience", Caller("E004", "UG_HR", True))  # unknown audience in a restricted collection

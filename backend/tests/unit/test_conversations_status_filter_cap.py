"""GET /v1/conversations and /v1/conversations/count must bound their comma-separated filters.

Both endpoints split a comma-separated `statuses` (and the count route also `sources`) into a
list that reaches an unchunked Firestore `in` filter in database/conversations.py:

    conversations_ref.where(filter=FieldFilter('status', 'in', statuses))

Firestore rejects an `in` filter with more than 30 values, and nothing wraps the query, so a
request repeating the query key past thirty raises out of the client and surfaces as an unhandled
HTTP 500 on the core conversation-list route the app hits constantly. ConversationStatus has five
legitimate values, so this is malformed-input surface, not a real client shape.

The fakes here mirror Firestore by raising above thirty values, so the tests prove the guard
rejects with 400 before the query is built, rather than only checking the HTTP status.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from datetime import datetime, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import routers.conversations as conv

_FIRESTORE_IN_LIMIT = 30

_START = datetime(2026, 9, 1, tzinfo=timezone.utc)
_END = datetime(2026, 9, 29, tzinfo=timezone.utc)


class _FirestoreLikeDB:
    """Records the filter it was asked for and raises past the real Firestore `in` limit."""

    def __init__(self):
        self.last_list_fields_only = None
        self.last_statuses = None
        self.last_sources = None
        self.last_include_discarded = None
        self.last_folder_id = None
        self.last_starred = None
        self.last_start_date = None
        self.last_end_date = None

    def _record(self, kwargs):
        self.last_folder_id = kwargs.get('folder_id')
        self.last_starred = kwargs.get('starred')
        self.last_start_date = kwargs.get('start_date')
        self.last_end_date = kwargs.get('end_date')

    def get_conversations_without_photos(self, uid, limit, offset, *, statuses=(), **kwargs):
        self.last_list_fields_only = kwargs.get('list_fields_only')
        self.last_statuses = list(statuses)
        self.last_sources = list(kwargs.get('sources') or [])
        self.last_include_discarded = kwargs.get('include_discarded')
        self._record(kwargs)
        if len(statuses) > _FIRESTORE_IN_LIMIT or len(self.last_sources) > _FIRESTORE_IN_LIMIT:
            raise Exception("'in' filters support a maximum of 30 elements.")
        return []

    def get_conversations_count(self, uid, *, statuses=(), sources=(), **kwargs):
        self.last_statuses = list(statuses)
        self.last_sources = list(sources)
        self._record(kwargs)
        if len(statuses) > _FIRESTORE_IN_LIMIT or len(sources) > _FIRESTORE_IN_LIMIT:
            raise Exception("'in' filters support a maximum of 30 elements.")
        return 0


@pytest.fixture
def db(monkeypatch):
    conv._count_cache.clear()
    monkeypatch.setattr(conv.conversation_visibility_counts, "count_revision", lambda uid: None)
    fake = _FirestoreLikeDB()
    monkeypatch.setattr(conv, "conversations_db", fake)
    monkeypatch.setattr(conv, "redact_conversations_for_list", lambda conversations: None)
    return fake


# --- list endpoint -----------------------------------------------------------------------


def test_list_oversized_statuses_rejected_before_db(db):
    oversized = ",".join(["completed"] * 40)

    with pytest.raises(HTTPException) as ei:
        conv.get_conversations(statuses=oversized, sources=None, start_date=None, end_date=None, uid="u1")

    assert ei.value.status_code == 400
    # The guard fires before the query is built: the Firestore-like fake never saw the filter.
    assert db.last_statuses is None


def test_list_normal_statuses_reach_db(db):
    result = conv.get_conversations(
        statuses="processing,completed", sources=None, start_date=None, end_date=None, uid="u1"
    )

    assert result == []
    assert db.last_statuses == ["processing", "completed"]


def test_list_hides_discarded_rows_by_default(db):
    conv.get_conversations(statuses="processing,completed", sources=None, start_date=None, end_date=None, uid="u1")

    assert db.last_include_discarded is False


def test_list_can_explicitly_include_discarded_rows(db):
    conv.get_conversations(
        statuses="processing,completed",
        sources=None,
        start_date=None,
        end_date=None,
        include_discarded=True,
        uid="u1",
    )

    assert db.last_include_discarded is True


# --- count endpoint ----------------------------------------------------------------------


def test_count_oversized_statuses_rejected_before_db(db):
    oversized = ",".join(["completed"] * 40)

    with pytest.raises(HTTPException) as ei:
        conv.get_conversations_count(statuses=oversized, sources=None, start_date=None, end_date=None, uid="u1")

    assert ei.value.status_code == 400
    assert db.last_statuses is None


def test_count_oversized_sources_rejected_before_db(db):
    oversized = ",".join(["omi"] * 40)

    with pytest.raises(HTTPException) as ei:
        conv.get_conversations_count(statuses=None, sources=oversized, start_date=None, end_date=None, uid="u1")

    assert ei.value.status_code == 400
    assert db.last_sources is None


def test_count_normal_filters_reach_db(db):
    result = conv.get_conversations_count(
        statuses="processing,completed", sources=None, start_date=None, end_date=None, uid="u1"
    )

    assert result == {"count": 0}
    assert db.last_statuses == ["processing", "completed"]


def test_list_multi_source_multi_status_rejected_before_db(db):
    with pytest.raises(HTTPException) as ei:
        conv.get_conversations(
            statuses="processing,completed",
            sources="omi,friend",
            start_date=None,
            end_date=None,
            uid="u1",
        )

    assert ei.value.status_code == 400
    assert db.last_statuses is None


def test_count_multi_source_multi_status_rejected_before_db(db):
    with pytest.raises(HTTPException) as ei:
        conv.get_conversations_count(
            statuses="processing,completed",
            sources="omi,friend",
            start_date=None,
            end_date=None,
            uid="u1",
        )

    assert ei.value.status_code == 400
    assert db.last_statuses is None
    assert db.last_sources is None


def test_list_single_source_multi_status_accepted(db):
    result = conv.get_conversations(
        statuses="processing,completed",
        sources="omi",
        start_date=_START,
        end_date=_END,
        folder_id="folder-a",
        starred=False,
        uid="u1",
    )

    assert result == []
    assert db.last_sources == ["omi"]
    assert db.last_statuses == ["processing", "completed"]
    assert db.last_folder_id == "folder-a"
    assert db.last_starred is False
    assert db.last_start_date == _START
    assert db.last_end_date == _END


def test_list_multi_source_single_status_accepted(db):
    result = conv.get_conversations(
        statuses="completed",
        sources="omi,friend",
        start_date=_START,
        end_date=_END,
        folder_id="folder-a",
        starred=False,
        uid="u1",
    )

    assert result == []
    assert db.last_sources == ["omi", "friend"]
    assert db.last_statuses == ["completed"]
    assert db.last_starred is False


def test_count_single_source_multi_status_accepted_and_echoed(db):
    result = conv.get_conversations_count(
        statuses="processing,completed",
        sources="omi",
        start_date=_START,
        end_date=_END,
        folder_id="folder-a",
        starred=False,
        uid="u1",
    )

    assert result == {"count": 0, "sources": ["omi"]}
    assert db.last_sources == ["omi"]
    assert db.last_statuses == ["processing", "completed"]
    assert db.last_folder_id == "folder-a"
    assert db.last_starred is False
    assert db.last_start_date == _START
    assert db.last_end_date == _END


def test_count_multi_source_single_status_accepted_and_echoed(db):
    result = conv.get_conversations_count(
        statuses="completed",
        sources="omi,friend",
        start_date=_START,
        end_date=_END,
        folder_id="folder-a",
        starred=False,
        uid="u1",
    )

    assert result == {"count": 0, "sources": ["omi", "friend"]}
    assert db.last_sources == ["omi", "friend"]
    assert db.last_statuses == ["completed"]
    assert db.last_starred is False


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(conv.router)
    app.dependency_overrides[conv.auth.get_current_user_uid] = lambda: "u1"
    with TestClient(app) as test_client:
        yield test_client


def test_wire_list_omitted_statuses_defaults_to_processing_completed(client, db):
    response = client.get("/v1/conversations")

    assert response.status_code == 200
    assert response.json() == []
    assert db.last_statuses == ["processing", "completed"]
    assert db.last_sources == []


def test_wire_list_empty_statuses_defaults_to_processing_completed(client, db):
    response = client.get("/v1/conversations", params={"statuses": ""})

    assert response.status_code == 200
    assert db.last_statuses == ["processing", "completed"]


def test_wire_count_omitted_statuses_counts_all_statuses(client, db):
    response = client.get("/v1/conversations/count")

    assert response.status_code == 200
    assert response.json() == {"count": 0, "sources": None}
    assert db.last_statuses == []


def test_wire_count_empty_statuses_counts_all_statuses(client, db):
    response = client.get("/v1/conversations/count", params={"statuses": ""})

    assert response.status_code == 200
    assert db.last_statuses == []


def test_wire_count_source_filter_echoed(client, db):
    response = client.get("/v1/conversations/count", params={"sources": "omi"})

    assert response.status_code == 200
    assert response.json() == {"count": 0, "sources": ["omi"]}
    assert db.last_sources == ["omi"]


def test_wire_list_dual_multi_rejected_before_db(client, db):
    response = client.get("/v1/conversations", params={"statuses": "processing,completed", "sources": "omi,friend"})

    assert response.status_code == 400
    assert db.last_statuses is None


def test_wire_count_dual_multi_rejected_before_db(client, db):
    response = client.get(
        "/v1/conversations/count", params={"statuses": "processing,completed", "sources": "omi,friend"}
    )

    assert response.status_code == 400
    assert db.last_statuses is None
    assert db.last_sources is None


def test_wire_count_single_axis_combinations_with_folder_starred_false_and_dates(client, db):
    response = client.get(
        "/v1/conversations/count",
        params={
            "statuses": "completed",
            "sources": "omi,friend",
            "folder_id": "folder-a",
            "starred": "false",
            "start_date": _START.isoformat(),
            "end_date": _END.isoformat(),
        },
    )

    assert response.status_code == 200
    assert response.json() == {"count": 0, "sources": ["omi", "friend"]}
    assert db.last_statuses == ["completed"]
    assert db.last_sources == ["omi", "friend"]
    assert db.last_folder_id == "folder-a"
    assert db.last_starred is False
    assert db.last_start_date == _START
    assert db.last_end_date == _END


def test_wire_list_single_source_multi_status_with_folder_starred_false_and_dates(client, db):
    response = client.get(
        "/v1/conversations",
        params={
            "statuses": "processing,completed",
            "sources": "omi",
            "folder_id": "folder-a",
            "starred": "false",
            "start_date": _START.isoformat(),
            "end_date": _END.isoformat(),
        },
    )

    assert response.status_code == 200
    assert response.json() == []
    assert db.last_statuses == ["processing", "completed"]
    assert db.last_sources == ["omi"]
    assert db.last_folder_id == "folder-a"
    assert db.last_starred is False
    assert db.last_start_date == _START
    assert db.last_end_date == _END


@pytest.mark.parametrize('capability,expected', [(None, False), ('0', False), ('2', False), ('1', True)])
def test_home_list_negotiates_explicit_capability(db, capability, expected):
    app = FastAPI()
    app.include_router(conv.router)
    app.dependency_overrides[conv.auth.get_current_user_uid] = lambda: 'u1'
    headers = {} if capability is None else {'X-Omi-Home-List-Transcript': capability}
    response = TestClient(app).get('/v1/conversations', headers=headers)
    assert response.status_code == 200
    assert db.last_list_fields_only is expected


def test_home_list_wire_omits_segments_only_with_evidence():
    base = dict(id='c', created_at=_START, started_at=_START, finished_at=_END, structured={'title': 'title'})
    legacy = conv.ConversationListRow(**base).model_dump(mode='json')
    assert legacy['transcript_segments'] == []
    assert 'home_list_transcript_evidence' not in legacy
    evidence = {'has_owner_speech': True, 'duration_seconds': 2, 'preview_prefix': 'Owner spoke.'}
    slim = conv.ConversationListRow(**base, home_list_transcript_evidence=evidence).model_dump(mode='json')
    assert 'transcript_segments' not in slim
    assert slim['home_list_transcript_evidence'] == evidence
    locked = conv.ConversationListRow(**base, home_list_transcript_evidence=evidence, is_locked=True).model_dump(
        mode='json'
    )
    assert locked['transcript_segments'] == []
    assert 'home_list_transcript_evidence' not in locked


@pytest.mark.parametrize(
    'enabled,capability,segments,expect_omitted',
    [
        ('true', '1', None, True),
        ('true', '1', [], False),
        ('false', '1', None, False),
        ('true', '2', None, False),
    ],
)
def test_negotiated_wire_preserves_missing_older_transcript(
    db, monkeypatch, enabled, capability, segments, expect_omitted
):
    monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', enabled)
    row = dict(id='c', created_at=_START, started_at=_START, finished_at=_END, structured={'title': 'title'})
    if segments is not None:
        row['transcript_segments'] = segments

    def read_page(*args, cursor_page, **kwargs):
        cursor_page.update(storage_rows=3, has_more=True, next_cursor='next-page')
        return [row]

    monkeypatch.setattr(db, 'get_conversations_without_photos', read_page)
    app = FastAPI()
    app.include_router(conv.router)
    app.dependency_overrides[conv.auth.get_current_user_uid] = lambda: 'u1'
    headers = {'X-Omi-Home-List-Transcript': capability}
    with TestClient(app) as client:
        # Transcript negotiation alone does not opt into resumable large pages.
        retry = client.get('/v1/conversations', headers=headers)
        assert retry.status_code == 429
        assert retry.headers['Retry-After'] == '2'
        assert 'X-Omi-Next-Cursor' not in retry.headers
        response = client.get('/v1/conversations?limit=50', headers=headers)
    assert response.status_code == 200
    assert response.headers['X-Omi-Conversation-Page-Size'] == '3'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Next-Cursor'] == 'next-page'
    wire = response.json()[0]
    assert ('transcript_segments' not in wire) is expect_omitted
    assert 'omit_unloaded_transcript' not in wire
    assert 'home_list_transcript_evidence' not in wire


_WIN_SWEEP = "limit=200&offset=0"
_WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.1 omi-windows/1.0.0 Electron/33.2.0"


@pytest.mark.parametrize(
    "version",
    [
        "1.0.0",
        "1.0.1",
        "1.0.33",
        "1.0.35",
        "1.0.0-dev",
        "1.0.35-custom.1",
        "1.0.35+custom.1",
        "1.0.9-",
        "1.0.35-(%$)/*[~];é",
    ],
)
@pytest.mark.parametrize("query", [_WIN_SWEEP, "offset=0&limit=200"])
def test_windows_cleanup_cannot_receive_cloud_delete_candidates(client, db, version, query):
    from utils.home_feed.windows_retention import OMI_WINDOWS_RETENTION_GUARD_TOTAL

    before = OMI_WINDOWS_RETENTION_GUARD_TOTAL._value.get()
    headers = {"User-Agent": _WIN_UA.replace("1.0.0 ", version + " ").encode(), "X-App-Platform": "windows"}
    if version == "1.0.0":
        headers.pop("X-App-Platform")
    response = client.get("/v1/conversations?" + query, headers=headers)
    assert response.status_code == 200
    assert response.json() == []
    assert response.headers["X-Omi-List-Truncated"] == "true"
    assert db.last_statuses is None
    assert OMI_WINDOWS_RETENTION_GUARD_TOTAL._value.get() == before + 1


@pytest.mark.parametrize(
    "query,agent,platform",
    [
        (_WIN_SWEEP + "&statuses=completed,processing", _WIN_UA, "windows"),
        (_WIN_SWEEP + "&statuses=", _WIN_UA, "windows"),
        (_WIN_SWEEP + "&other=1", _WIN_UA, "windows"),
        (_WIN_SWEEP + "&offset=0", _WIN_UA, "windows"),
        ("limit=200", _WIN_UA, "windows"),
        ("limit=200&offset=1", _WIN_UA, "windows"),
        ("limit=100&offset=0", _WIN_UA, "windows"),
        ("limit=50&offset=0", _WIN_UA, "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.100 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.37 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("Windows NT", "Linux"), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("Electron/33.2.0", "Electron/"), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.36 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.36-custom.1 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.350 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.350-custom.1 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.035 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.35.1 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.35custom "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.0.35_custom "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("1.0.0 ", "1.1.35-custom.1 "), "windows"),
        ("limit=100&offset=0", _WIN_UA.replace("1.0.0 ", "1.0.35-custom.1 "), "windows"),
        (_WIN_SWEEP + "&statuses=completed", _WIN_UA.replace("1.0.0 ", "1.0.35-custom.1 "), "windows"),
        (_WIN_SWEEP, _WIN_UA.replace("omi-windows", "other-omi-windows"), "windows"),
        (_WIN_SWEEP, _WIN_UA.split(" Electron")[0], "windows"),
        (_WIN_SWEEP, "Electron/33.2.0", "windows"),
        (_WIN_SWEEP, _WIN_UA, "macos"),
        (_WIN_SWEEP, "Omi/0.12.592", "macos"),
        (_WIN_SWEEP, "Dart/3.11", "ios"),
        (_WIN_SWEEP, "Dart/3.11", "android"),
        (_WIN_SWEEP, "curl/8.7", None),
    ],
)
def test_other_conversation_readers_still_reach_storage(client, db, query, agent, platform):
    headers = {"User-Agent": agent}
    if platform:
        headers["X-App-Platform"] = platform
    response = client.get("/v1/conversations?" + query, headers=headers)
    assert response.status_code == 200
    assert db.last_statuses is not None
    assert "X-Omi-List-Truncated" not in response.headers


@pytest.mark.parametrize("code", [401, 429])
def test_windows_cleanup_still_requires_admission(client, db, code):
    def deny():
        raise HTTPException(status_code=code)

    client.app.dependency_overrides[conv.auth.get_current_user_uid] = deny
    response = client.get(
        "/v1/conversations?" + _WIN_SWEEP, headers={"User-Agent": _WIN_UA, "X-App-Platform": "windows"}
    )
    assert response.status_code == code
    assert db.last_statuses is None

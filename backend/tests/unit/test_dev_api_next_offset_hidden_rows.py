"""GET /v1/dev/user/conversations: ``X-Omi-Next-Offset`` counts storage rows, not visible rows (#22421).

The offset branch (``include_transcript=true``, ``folder_id`` or ``starred``) pages by raw storage
offset. Hidden rows (Dream duplicates, legacy discards) are read and skipped inside the data layer,
so the next offset must advance by the storage rows consumed, otherwise the next page starts early
and repeats conversations.

The fake store below applies a real raw offset and a visible filter and reports consumption through
``cursor_page`` the way ``database.conversations._PageFill`` does.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from testing.import_isolation import AutoMockModule, stub_modules

pytestmark = pytest.mark.usefixtures('nothing_deleted')

PATH = "/v1/dev/user/conversations"
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
# database.conversations._UNBUDGETED_HIDDEN_ROW_SKIP_CAP / _HIDDEN_ROW_PAGE_SKIP_CAP.
HIDDEN_CAP_UNBUDGETED = 64
HIDDEN_CAP_BUDGETED = 512


def row(cid, hidden=False):
    return {
        "id": cid,
        "created_at": NOW,
        "started_at": NOW,
        "finished_at": NOW,
        "hidden": hidden,
        "structured": {"title": cid, "overview": "", "emoji": "", "category": "other"},
        "transcript_segments": [],
        "status": "completed",
    }


class FakeStore:
    """Newest-first storage rows; hidden rows are read but never returned."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.report_storage_rows = True

    def read(self, uid, limit, offset, **kwargs):
        self.calls.append({"limit": limit, "offset": offset, **kwargs})
        page = kwargs.get("cursor_page")
        # Like _PageFill: hidden rows count against a cap (64 without a list budget, 512 with one);
        # reaching it ends the page short with has_more still true.
        cap = HIDDEN_CAP_BUDGETED if kwargs.get("budget") is not None else HIDDEN_CAP_UNBUDGETED
        visible, consumed, skipped = [], 0, 0
        for stored in self.rows[offset:]:
            consumed += 1
            if stored["hidden"]:
                skipped += 1
                if skipped >= cap:
                    break
                continue
            visible.append(dict(stored))
            if len(visible) >= limit:
                break
        if page is not None and self.report_storage_rows:
            page["storage_rows"] = consumed
            page["has_more"] = offset + consumed < len(self.rows)
            page["hidden_rows"] = consumed - len(visible)
        return visible


# Heavy backend modules the router imports but this route never reaches; same list the
# sibling test_developer_error_sanitization.py stubs, here restored on teardown.
STUBBED_MODULES = (
    "cachetools",
    "google.cloud.tasks_v2",
    "ulid",
    "pinecone",
    "typesense",
    "opuslib",
    "pydub",
    "pusher",
    "modal",
    "database._client",
    "database.redis_db",
    "database.conversations",
    "database.memories",
    "database.action_items",
    "database.folders",
    "database.users",
    "database.user_usage",
    "database.vector_db",
    "database.chat",
    "database.apps",
    "database.goals",
    "database.notifications",
    "database.mem_db",
    "database.mcp_api_key",
    "database.daily_summaries",
    "database.fair_use",
    "database.auth",
    "database.knowledge_graph",
    "database.dev_api_key",
    "database.firestore_read_metrics",
    "firebase_admin",
    "firebase_admin.messaging",
    "firebase_admin.auth",
    "firebase_admin.credentials",
    "firebase_admin.firestore",
    "google.cloud.firestore",
    "google.cloud.firestore_v1",
    "utils.other.storage",
    "utils.stt.pre_recorded",
    "utils.stt.vad",
    "utils.fair_use",
    "utils.subscription",
    "utils.conversations.process_conversation",
    "utils.conversations.location",
    "utils.conversations.lifecycle",
    "utils.notifications",
    "utils.apps",
    "utils.llm.memories",
    "utils.llm.chat",
    "utils.llm.knowledge_graph",
)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("HOME_TRANSCRIPTION_PRESENTATION_GATE", "off")
    monkeypatch.setenv("OMI_EXTERNAL_LIST_CACHE_ENABLED", "false")
    monkeypatch.setenv("OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED", "false")
    store = FakeStore([])
    stubs = {name: AutoMockModule(name) for name in STUBBED_MODULES}
    stubs["firebase_admin.auth"].InvalidIdTokenError = type("InvalidIdTokenError", (Exception,), {})
    with stub_modules(stubs):
        from routers import developer

        app = FastAPI()
        app.include_router(developer.router)
        app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: SimpleNamespace(
            uid="owner", app_id="app", key_id="key", scopes=["conversations:read"]
        )
        monkeypatch.setattr(developer, "check_conversation_transcript_read_limit", lambda *a, **k: None)
        monkeypatch.setattr(developer, "populate_speaker_names", lambda *a, **k: None)
        monkeypatch.setattr(developer, "populate_folder_names", lambda *a, **kwargs: None)
        monkeypatch.setattr(developer.conversations_db, "get_conversations_without_photos", store.read)
        yield TestClient(app), store, developer


def visible_ids(response):
    return [conversation["id"] for conversation in response.json()]


def next_offset(response):
    value = response.headers.get("X-Omi-Next-Offset")
    return None if value is None else int(value)


# Each variant routes through the offset branch, not the cursor branch.
OFFSET_BRANCH_QUERIES = [
    "include_transcript=true",
    "folder_id=folder-1",
    "starred=true",
]


@pytest.mark.parametrize("query", OFFSET_BRANCH_QUERIES)
def test_next_offset_skips_hidden_row_inside_page(api, query):
    client, store, _ = api
    store.rows = [row("c5"), row("dup", hidden=True), row("c4"), row("c3")]

    response = client.get(f"{PATH}?limit=2&{query}")

    assert visible_ids(response) == ["c5", "c4"]
    assert response.headers["X-Omi-Has-More"] == "true"
    # Rows consumed: c5, dup, c4, plus the c3 lookahead = 4; the lookahead is not returned.
    assert next_offset(response) == 3


@pytest.mark.parametrize("query", OFFSET_BRANCH_QUERIES)
def test_following_next_offset_lists_each_visible_conversation_once(api, query):
    client, store, _ = api
    # Hidden rows at the start, in the middle and at the end of the store.
    store.rows = [
        row("h0", hidden=True),
        row("c9"),
        row("h1", hidden=True),
        row("h2", hidden=True),
        row("c8"),
        row("c7"),
        row("h3", hidden=True),
        row("c6"),
        row("c5"),
        row("h4", hidden=True),
        row("h5", hidden=True),
    ]
    expected = [stored["id"] for stored in store.rows if not stored["hidden"]]

    seen, offset = [], 0
    for _ in range(len(store.rows) + 1):
        response = client.get(f"{PATH}?limit=2&offset={offset}&{query}")
        assert response.status_code == 200
        seen.extend(visible_ids(response))
        following = next_offset(response)
        if response.headers["X-Omi-Has-More"] != "true" or following is None:
            break
        assert following > offset, "the next offset must advance"
        offset = following
    else:
        pytest.fail("pagination did not terminate")

    assert seen == expected


def test_no_hidden_rows_keeps_offset_plus_page_length(api):
    client, store, _ = api
    store.rows = [row(f"c{n}") for n in range(6)]

    response = client.get(f"{PATH}?limit=2&offset=2&include_transcript=true")

    assert visible_ids(response) == ["c2", "c3"]
    assert next_offset(response) == 4


def test_lookahead_row_is_the_first_row_of_the_next_page(api):
    client, store, _ = api
    store.rows = [row("c3"), row("c2"), row("c1"), row("c0")]

    first = client.get(f"{PATH}?limit=2&include_transcript=true")
    assert visible_ids(first) == ["c3", "c2"]
    assert next_offset(first) == 2

    second = client.get(f"{PATH}?limit=2&offset=2&include_transcript=true")
    assert visible_ids(second) == ["c1", "c0"]


def test_cursor_mode_is_untouched(api, monkeypatch):
    client, store, developer = api
    monkeypatch.setattr(
        developer,
        "conversation_cards_page_core",
        lambda *a, **k: ([row("c2"), row("c1")], "opaque-cursor"),
    )

    response = client.get(f"{PATH}?limit=2")

    assert response.status_code == 200
    assert response.headers["X-Omi-Next-Cursor"] == "opaque-cursor"
    assert "X-Omi-Next-Offset" not in response.headers
    assert store.calls == [], "the offset branch must not run in cursor mode"


def test_missing_storage_rows_falls_back_to_the_visible_count(api):
    client, store, _ = api
    store.report_storage_rows = False
    store.rows = [row("c3"), row("c2"), row("c1")]

    response = client.get(f"{PATH}?limit=2&include_transcript=true")

    assert visible_ids(response) == ["c3", "c2"]
    assert next_offset(response) == 2


def test_empty_page_sends_no_next_offset(api):
    client, store, _ = api
    store.rows = [row("h0", hidden=True), row("h1", hidden=True)]

    response = client.get(f"{PATH}?limit=2&include_transcript=true")

    assert response.status_code == 200
    assert response.json() == []
    assert "X-Omi-Next-Offset" not in response.headers


@pytest.fixture(params=[False, True], ids=["budget-off", "budget-on"])
def budgeted(request, api, monkeypatch):
    """Runs the test with the Developer list budget off (64-row hidden cap) and on (512)."""
    _, _, developer = api
    if request.param:
        budget = SimpleNamespace(truncated=False, observe=lambda *a, **k: None)
        monkeypatch.setattr(developer.external_lists, "developer_conversation_list_budget", lambda *a, **k: budget)
    return HIDDEN_CAP_BUDGETED if request.param else HIDDEN_CAP_UNBUDGETED


def walk(client, query="include_transcript=true", limit=2):
    """Follow X-Omi-Next-Offset from offset 0 and return every conversation id listed, in order."""
    seen, offset = [], 0
    for _ in range(1000):
        response = client.get(f"{PATH}?limit={limit}&offset={offset}&{query}")
        assert response.status_code == 200
        seen.extend(visible_ids(response))
        following = next_offset(response)
        if response.headers["X-Omi-Has-More"] != "true" or following is None:
            return seen
        assert following > offset, "the next offset must advance"
        offset = following
    pytest.fail("pagination did not terminate")


@pytest.mark.parametrize("position", ["top", "middle"])
def test_hidden_run_past_cap_still_lists_every_visible_conversation_once(api, budgeted, position):
    client, store, _ = api
    run = [row(f"h{n}", hidden=True) for n in range(budgeted + 6)]
    head = [row("c9"), row("c8")] if position == "middle" else []
    store.rows = head + run + [row(f"c{n}") for n in range(7, 0, -1)]
    expected = [stored["id"] for stored in store.rows if not stored["hidden"]]

    assert walk(client) == expected


def test_all_hidden_page_with_more_rows_still_sends_next_offset(api, budgeted):
    client, store, _ = api
    store.rows = [row(f"h{n}", hidden=True) for n in range(budgeted + 3)] + [row("c2"), row("c1")]

    response = client.get(f"{PATH}?limit=2&include_transcript=true")

    assert response.json() == []
    assert response.headers["X-Omi-Has-More"] == "true"
    # The capped read consumed exactly `cap` hidden rows; resume right after them.
    assert next_offset(response) == budgeted

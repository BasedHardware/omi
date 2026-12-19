"""Regression test: GET /v1/mcp/conversations/search must bound ``limit`` to 1..100
like the other two callers of the shared conversation-search core.

``search_conversation_hits`` (utils/mcp_server/handlers/conversations.py) has three
callers. The hosted MCP tool bounds its limit with
``parse_mcp_int(..., minimum=1, maximum=100)`` and the Developer API route declares
``Query(10, ge=1, le=100)``. The REST route in routers/mcp.py forwarded the raw
client value.

The core clamps what it asks each index for, but slices the merged hits with the raw
value (``ranked[:limit]`` / ``conversations[:limit]``), so before the fix:

- ``limit=0`` ran the embedding and both index queries, then returned ``[]``;
- ``limit=-1`` dropped the last hit, which is every hit the 1-wide queries found;
- ``limit=1000`` hydrated and returned up to 500 conversations, five times the
  bound every other caller of the same core enforces.

The first two are an HTTP 200 with an empty list for a query that has matches.

Same seam as tests/unit/test_mcp_conversations_pagination_clamp.py: import the router
module normally, monkeypatch its references, and call the handler directly.
"""

import os
from datetime import timezone

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', 'test_secret_for_ci_only_0123456789')
os.environ.setdefault('OPENAI_API_KEY', 'sk-fake')
os.environ.setdefault('PINECONE_API_KEY', 'fake')

import routers.mcp as mcp_router

UID = 'user-1'


@pytest.fixture
def captured(monkeypatch):
    """Record the limit the route hands to the shared search core."""
    seen = {}

    def _fake_core(uid, query, *, limit, start_dt, end_dt, **kwargs):
        seen['uid'] = uid
        seen['query'] = query
        seen['limit'] = limit
        return []

    monkeypatch.setattr(mcp_router.mcp_conversation_handlers, 'search_conversations_core', _fake_core)
    # The date window resolves the account timezone from storage; it is not under test.
    monkeypatch.setattr(mcp_router, 'local_date_window', lambda uid, start, end, name=None: (None, None, timezone.utc))
    return seen


@pytest.mark.parametrize('requested', [0, -1, -10_000_000])
def test_non_positive_limit_is_raised_to_one(captured, requested):
    """A zero or negative limit must reach the core as 1, never as a slice bound
    that empties a result set that has matches."""
    result = mcp_router.search_conversations(query='budget review', limit=requested, uid=UID)

    assert result == []
    assert captured['limit'] == 1


@pytest.mark.parametrize('requested', [101, 1000, 10**30])
def test_oversized_limit_is_capped_at_one_hundred(captured, requested):
    """The cap matches the hosted tool and the Developer API search route."""
    mcp_router.search_conversations(query='budget review', limit=requested, uid=UID)

    assert captured['limit'] == 100


@pytest.mark.parametrize('requested', [1, 10, 50, 100])
def test_in_range_limit_passes_through_unchanged(captured, requested):
    """Control: every in-range value, including both edges, is forwarded as sent."""
    mcp_router.search_conversations(query='budget review', limit=requested, uid=UID)

    assert captured['limit'] == requested
    assert captured['uid'] == UID
    assert captured['query'] == 'budget review'


def test_omitted_limit_keeps_the_default_of_ten(captured):
    mcp_router.search_conversations(query='budget review', uid=UID)

    assert captured['limit'] == 10


# HTTP boundary: the same contract through FastAPI's request parsing, so a future switch to
# ``Query(ge=1, le=100)`` (which would answer 422 instead of clamping) is a visible change.


@pytest.fixture
def http_client(captured):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(mcp_router.router)
    app.dependency_overrides[mcp_router.get_uid_with_mcp_conversations_read] = lambda: UID
    return TestClient(app)


@pytest.mark.parametrize(
    'raw, forwarded',
    [('0', 1), ('-5', 1), ('1000', 100), ('25', 25)],
)
def test_http_request_answers_200_and_forwards_clamped_limit(http_client, captured, raw, forwarded):
    response = http_client.get('/v1/mcp/conversations/search', params={'query': 'budget review', 'limit': raw})

    assert response.status_code == 200
    assert response.json() == []
    assert captured['limit'] == forwarded
    assert captured['uid'] == UID


def test_http_request_without_limit_forwards_default_of_ten(http_client, captured):
    response = http_client.get('/v1/mcp/conversations/search', params={'query': 'budget review'})

    assert response.status_code == 200
    assert captured['limit'] == 10

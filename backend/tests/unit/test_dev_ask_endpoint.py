"""The Developer-API ask endpoint answers from the user's own conversations.

POST /v1/dev/user/ask semantically searches the caller's conversations, then synthesizes
a cited answer from the most relevant ones via the same RAG the chat surface uses. It is
read-only, and must not invoke the LLM when no relevant conversation is found.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import dependencies as deps
import routers.developer as dev
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from requests.exceptions import ReadTimeout
from tests.support.skipped_sleep import SkippedSleep
from utils.conversations import search as conversation_search
from utils.conversations.search import ConversationSearchUnavailableError
from utils.llm import chat
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, REQUEST_STARTED_MONOTONIC_STATE_KEY

pytestmark = pytest.mark.usefixtures('nothing_deleted')


def _conv(cid="c1", title="Pricing sync", overview="We discussed pricing.", text="Raise prices 10%."):
    return SimpleNamespace(
        id=cid,
        structured=SimpleNamespace(title=title, overview=overview),
        transcript_segments=[SimpleNamespace(text=text)],
        created_at=datetime(2026, 7, 20, tzinfo=timezone.utc),
    )


def test_ask_answers_from_conversations_without_reading_saved_facts():
    with patch.object(dev, "search_conversations", return_value={"items": [{"id": "c1"}]}), patch.object(
        dev.conversations_db, "get_conversations_by_id", return_value=[{"id": "c1"}]
    ), patch.object(dev, "deserialize_conversations", return_value=[_conv()]), patch.object(
        chat, "get_prompt_memories"
    ) as read_facts, patch.object(
        chat, "track_usage"
    ), patch.object(
        chat, "get_llm"
    ) as get_llm:
        model = get_llm.return_value
        model.invoke.return_value.content = "You decided to raise prices 10%.[1]"
        resp = dev.ask_conversations(dev.DeveloperAskRequest(question="what did I decide about pricing?"), uid="u1")

    read_facts.assert_not_called()
    model.invoke.assert_called_once()
    prompt = model.invoke.call_args.args[0]
    assert "Raise prices 10%." in prompt
    assert "You MUST cite" in prompt
    assert resp.answer == "You decided to raise prices 10%.[1]"
    assert [s.id for s in resp.sources] == ["c1"]
    assert resp.sources[0].title == "Pricing sync"


def test_ask_does_not_call_the_llm_when_no_conversation_matches():
    with patch.object(dev, "search_conversations", return_value={"items": []}), patch.object(dev, "qa_rag") as qa:
        resp = dev.ask_conversations(dev.DeveloperAskRequest(question="anything?"), uid="u1")

    assert "couldn't find" in resp.answer.lower()
    assert resp.sources == []
    qa.assert_not_called()  # no billable RAG call on an empty retrieval


def test_ask_excludes_discarded_conversations_from_retrieval():
    """Discarded/deleted conversations must never reach the LLM. search_conversations
    defaults include_discarded=True, so the endpoint must override it to False
    (maintainer review on #10314)."""
    with patch.object(dev, "search_conversations", return_value={"items": []}) as search, patch.object(dev, "qa_rag"):
        dev.ask_conversations(dev.DeveloperAskRequest(question="q"), uid="u1")

    assert search.call_args.kwargs.get("include_discarded") is False


def test_ask_drops_a_locked_conversation_even_when_the_search_index_is_stale():
    """The search index's is_locked can lag Firestore, so a stale hit could surface a
    since-locked conversation. The endpoint must re-check is_locked on the authoritative
    record and never send a locked conversation into the LLM (maintainer review on
    #10314)."""
    locked = {"id": "c1", "is_locked": True}
    unlocked = {"id": "c2"}
    with patch.object(dev, "search_conversations", return_value={"items": [{"id": "c1"}, {"id": "c2"}]}), patch.object(
        dev.conversations_db, "get_conversations_by_id", return_value=[locked, unlocked]
    ), patch.object(
        dev, "deserialize_conversations", side_effect=lambda raw: [_conv(cid=c["id"]) for c in raw]
    ) as deser, patch.object(
        dev, "qa_rag", return_value="answer"
    ):
        resp = dev.ask_conversations(dev.DeveloperAskRequest(question="q"), uid="u1")

    # The locked conversation was filtered before hydration; only the unlocked one remains.
    passed_to_deserialize = deser.call_args.args[0]
    assert [c["id"] for c in passed_to_deserialize] == ["c2"]
    assert [s.id for s in resp.sources] == ["c2"]


def test_ask_endpoint_is_bound_to_the_dev_ask_rate_limited_dependency():
    """The billable LLM endpoint carries its own tight per-key budget (dev:ask), not the
    cheap dev:conversations_read list limit — a leaked/overused key can't run the RAG path
    unbounded. Regression for the maintainer review on #10314."""
    from utils.rate_limit_config import RATE_POLICIES

    # dev:ask exists and is no looser than the LLM conversation-create budget, and tighter
    # than the cheap list-read limit the endpoint would otherwise have ridden.
    assert "dev:ask" in RATE_POLICIES
    assert RATE_POLICIES["dev:ask"][0] <= RATE_POLICIES["dev:conversations"][0]
    assert RATE_POLICIES["dev:ask"][0] < RATE_POLICIES["dev:conversations_read"][0]

    # The endpoint's auth dependency is the rate-limited one, and it enforces exactly the
    # dev:ask policy (fail-closed per-key) before returning the uid.
    enforced = {}

    async def fake_enforce(*, request, auth, policy_name):
        enforced["policy"] = policy_name

    auth = SimpleNamespace(uid="u1", app_id="a1", key_id="k1", scopes=["conversations:read"])
    with patch.object(deps, "check_developer_api_key_rate_limit", fake_enforce):
        uid = asyncio.run(deps.get_uid_with_conversations_read_ask(auth=auth, request=None))

    assert uid == "u1"
    assert enforced["policy"] == "dev:ask"


def test_ask_rejects_invalid_timezone():
    with pytest.raises(ValueError, match="valid IANA timezone"):
        dev.DeveloperAskRequest(question="when?", timezone="Not/A_Timezone")


@pytest.mark.parametrize("error", [ConversationSearchUnavailableError("down"), ListReadBudgetExhausted("deadline")])
def test_ask_maps_search_outage_to_503(error):
    with patch.object(dev, "search_conversations", side_effect=error):
        with pytest.raises(HTTPException) as exc_info:
            dev.ask_conversations(dev.DeveloperAskRequest(question="when?"), uid="u1")

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Search temporarily unavailable"


def test_ask_typesense_read_timeout_uses_request_budget_and_returns_503(monkeypatch, caplog):
    app = FastAPI()
    app.include_router(dev.router)
    app.dependency_overrides[dev.get_uid_with_conversations_read_ask] = lambda: "u1"

    @app.middleware("http")
    async def stamp_request_start(request, call_next):
        setattr(request.state, REQUEST_STARTED_MONOTONIC_STATE_KEY, time.monotonic() - 1)
        return await call_next(request)

    monkeypatch.setenv("TYPESENSE_CONNECTION_TIMEOUT_SECONDS", "5")
    stalled_read = SkippedSleep(monkeypatch)
    with patch.object(conversation_search.typesense, "Client") as client, patch.object(
        dev, "search_conversations", wraps=conversation_search.search_conversations
    ) as search:
        typesense_read = client.return_value.collections["conversations"].documents.search

        def read_timeout(_parameters):
            config = client.call_args.args[0]
            assert config["num_retries"] == 0
            assert config["retry_interval_seconds"] == 0
            assert 0 < config["connection_timeout_seconds"] <= 4.75
            stalled_read.sleep(config["connection_timeout_seconds"])
            raise ReadTimeout("injected Typesense read timeout")

        typesense_read.side_effect = read_timeout
        with TestClient(app) as http:
            started = time.monotonic()
            response = http.post("/v1/dev/user/ask", json={"question": "when?"})
            elapsed = time.monotonic() - started

    assert response.status_code == 503
    assert response.json() == {"detail": "Search temporarily unavailable"}
    assert elapsed < 5  # One second of the six-second request target was already spent.
    assert isinstance(search.call_args.kwargs["read_budget"], ListReadBudget)
    typesense_read.assert_called_once()
    records = [record for record in caplog.records if getattr(record, "event", None) == "developer_ask_search_503"]
    assert len(records) == 1
    assert records[0].route == "/v1/dev/user/ask"
    assert records[0].raise_site == "developer_ask_search_unavailable"
    assert records[0].http_status == 503
    assert records[0].elapsed_ms <= 6000


def test_ask_lives_on_public_developer_api_not_app_client_firebase():
    """POST /v1/dev/user/ask is developerApiKey-only. It must not appear in the Firebase
    app-client OpenAPI (which would stamp firebaseBearer and mis-teach agents/SDKs).
    Regression for the docs-accuracy review on #10314."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    public = json.loads((root / "docs/api-reference/openapi.json").read_text(encoding='utf-8'))
    app_client = json.loads((root / "docs/api-reference/app-client-openapi.json").read_text(encoding='utf-8'))

    ask = public["paths"]["/v1/dev/user/ask"]["post"]
    assert ask["security"] == [{"developerApiKey": []}]
    assert "/v1/dev/user/ask" not in app_client["paths"]

"""Exercise the one-request Typesense protocol without a provider."""

import json
from datetime import datetime, timezone

import httpx
import pytest

from google.protobuf.timestamp_pb2 import Timestamp

from jobs import memory_search_refresh as job
from utils.memory import atom_keyword_index as index


@pytest.fixture
def replies(monkeypatch):
    monkeypatch.setenv("TYPESENSE_HOST", "example.invalid")
    monkeypatch.setenv("TYPESENSE_HOST_PORT", "443")
    monkeypatch.setenv("TYPESENSE_API_KEY", "test")
    seen = []
    pending = []

    def handle(request):
        seen.append(request)
        assert set(request.extensions["timeout"].values()) == {10}
        return pending.pop(0)

    client = httpx.Client
    monkeypatch.setattr(index.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    return pending, seen


def test_bulk(replies):
    pending, seen = replies
    docs = [{"userId": "a", "id": str(n), "content": "line\nbreak"} for n in range(2)]
    pending.extend(
        [
            httpx.Response(200, text='{"success":true}\n{"success":true}\n'),
            httpx.Response(200, text="\n".join(map(json.dumps, docs))),
            httpx.Response(200, json={"num_deleted": 1}),
            httpx.Response(200, json={"num_deleted": 1}),
        ]
    )
    index.bulk_keywords("a", "send", docs)
    assert index.bulk_keywords("a", "list", []) == {"0", "1"}
    index.bulk_keywords("a", "remove", ["1"])
    index.bulk_keywords("a", "purge", [])
    send, export, remove, purge = seen
    assert send.url.params["action"] == "upsert"
    assert [json.loads(line) for line in send.content.splitlines()] == docs
    assert export.url.params["filter_by"] == purge.url.params["filter_by"] == "userId:=`a`"
    assert remove.url.params["filter_by"] == "userId:=`a` && id:=[`1`]"


@pytest.mark.parametrize(
    "action, status, text",
    [
        ("send", 503, ""),
        ("send", 302, ""),
        ("send", 200, ""),
        ("send", 200, '{"success":false}'),
        ("list", 200, '{"userId":"other","id":"1"}'),
    ],
)
def test_uncertain(replies, action, status, text):
    pending, seen = replies
    pending.append(httpx.Response(status, text=text))
    with pytest.raises((ValueError, httpx.HTTPStatusError)):
        index.bulk_keywords("a", action, [{}])
    assert len(seen) == 1


def test_server_time_representation():
    # Group queries expose a raw protobuf. Direct reads expose an aware datetime.
    cutoff = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=timezone.utc)
    raw = Timestamp()
    raw.FromDatetime(cutoff)
    assert job.instant(raw) == job.instant(cutoff)
    raw.nanos += 1
    assert not job.instant(raw) < cutoff
    raw.nanos -= 1001
    assert job.instant(raw) < cutoff


@pytest.mark.parametrize("size", [0, 1, 99, 100, 101, 200, 301])
def test_batches_preserve_order(size):
    values = list(range(size))
    parts = list(job.batches(values))
    assert all(0 < len(part) <= 100 for part in parts)
    assert [value for part in parts for value in part] == values

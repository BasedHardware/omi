"""Company-paid desktop OCR document embeddings stay off unless OMI_DESKTOP_OCR_EMBED_ENABLED."""

import json

import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers

from utils.llm import desktop_ocr_embedding as ocr

BATCH = json.dumps(
    {"requests": [{"content": {"parts": [{"text": "frame"}]}, "taskType": "RETRIEVAL_DOCUMENT"}]}
).encode()

QUERY = json.dumps({"content": {"parts": [{"text": "search"}]}, "taskType": "RETRIEVAL_QUERY"}).encode()

MACOS = {"X-Omi-Client-Platform": "macos"}

# User-Agents recorded on the desktop proxy. Windows through 1.0.35 and macOS through 0.12.438 send no platform header.
_WINDOWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "omi-windows/{} Chrome/142.0.7444.265 Electron/39.8.10 Safari/537.36"
)
HEADERLESS_DESKTOP = [
    _WINDOWS_UA.format("1.0.0"),
    _WINDOWS_UA.format("1.0.35"),
    "Omi/12144 CFNetwork/3860.600.21 Darwin/25.5.0",
    "Omi/12447 CFNetwork/3896.300.71.1.4 Darwin/27.3.0",
]

QUERY_ITEM = {"content": {}, "taskType": "RETRIEVAL_QUERY"}


@pytest.mark.parametrize(
    ("action", "body", "document"),
    [
        ("embedContent", {"content": {}, "taskType": "RETRIEVAL_DOCUMENT"}, True),
        ("batchEmbedContents", {"requests": [{"taskType": "RETRIEVAL_DOCUMENT"}]}, True),
        # A Rewind or task search query is not a document.
        ("embedContent", {"content": {}, "taskType": "RETRIEVAL_QUERY"}, False),
        ("batchEmbedContents", {"requests": []}, False),
        ("generateContent", {"taskType": "RETRIEVAL_DOCUMENT"}, False),
    ],
)
def test_only_embedding_requests_can_hold_a_document(action, body, document):
    assert ocr.contains_document_embedding(action, json.dumps(body).encode()) is document
    assert ocr.contains_document_embedding(action, b"not json") is False


@pytest.mark.parametrize(
    ("item", "search"),
    [
        (QUERY_ITEM, True),
        ({"task_type": " retrieval_query "}, True),
        ({"content": {}}, False),
        ({"taskType": None}, False),
        ({"task_type": " "}, False),
        ({"taskType": "RETRIEVAL_DOCUMENT"}, False),
        ({"taskType": "SEMANTIC_SIMILARITY"}, False),
        ({"taskType": "TASK_TYPE_UNSPECIFIED"}, False),
        ({"taskType": 1}, False),
        ({"taskType": "RETRIEVAL_QUERY", "task_type": "CLUSTERING"}, False),
    ],
)
def test_only_a_typed_query_is_a_search(item, search):
    for action, body in (("embedContent", item), ("batchEmbedContents", {"requests": [QUERY_ITEM, item]})):
        assert ocr.only_search_queries(action, json.dumps(body).encode()) is search
    assert ocr.only_search_queries("generateContent", b"{}") is True


@pytest.mark.parametrize(
    ("items", "contains"),
    [
        ([{"taskType": "RETRIEVAL_DOCUMENT"}, {"taskType": "RETRIEVAL_QUERY"}], True),
        ([{"content": {}}, {"taskType": "RETRIEVAL_DOCUMENT"}], True),
        ([{"task_type": "RETRIEVAL_DOCUMENT"}], True),
        ([{"taskType": "RETRIEVAL_DOCUMENT "}], True),
        ([{"taskType": "retrieval_document"}], True),
        ([{"taskType": 2}], True),
        ([{"taskType": "RETRIEVAL_QUERY"}, {"content": {}}, {"task_type": "SEMANTIC_SIMILARITY"}], False),
        ([], False),
    ],
)
def test_any_document_in_any_accepted_spelling_is_found(items, contains):
    assert ocr.contains_document_embedding("batchEmbedContents", json.dumps({"requests": items}).encode()) is contains
    if len(items) == 1:
        assert ocr.contains_document_embedding("embedContent", json.dumps(items[0]).encode()) is contains


@pytest.fixture
def company_paid(monkeypatch):
    monkeypatch.delenv("OMI_DESKTOP_OCR_EMBED_ENABLED", raising=False)
    monkeypatch.setattr(ocr, "get_byok_key", lambda _provider: None)


def test_one_document_refuses_a_mixed_batch(company_paid):
    mixed = json.dumps({"requests": [QUERY_ITEM, {"content": {}}, {"taskType": "RETRIEVAL_DOCUMENT"}]}).encode()
    with pytest.raises(HTTPException) as refused:
        ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", mixed, MACOS)
    assert refused.value.status_code == 402


def test_the_macs_untyped_task_search_is_not_indexing(company_paid):
    ocr.refuse_company_paid_ocr_embedding("user-1", "embedContent", b'{"content": {}}', MACOS)


def test_company_paid_document_embedding_is_refused(company_paid):
    with pytest.raises(HTTPException) as refused:
        ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH, MACOS)
    assert refused.value.status_code == 402
    assert refused.value.detail == {"error": "plan_gated", "reason": "cloud_ocr_embedding_disabled"}


def test_release_probe_and_switch_on_pass(company_paid, monkeypatch):
    ocr.refuse_company_paid_ocr_embedding(ocr.RELEASE_PROBE_UID, "batchEmbedContents", BATCH, MACOS)
    monkeypatch.setenv("OMI_DESKTOP_OCR_EMBED_ENABLED", "true")
    ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH, MACOS)


@pytest.mark.parametrize(
    ("validated", "byok_uid", "refused"), [(True, "user-1", False), (False, "user-1", True), (True, "other", True)]
)
def test_only_this_owners_validated_byok_is_exempt(company_paid, monkeypatch, validated, byok_uid, refused):
    monkeypatch.setattr(ocr, "get_byok_key", lambda _provider: "byok-key")
    monkeypatch.setattr(ocr, "has_validated_byok_keys", lambda: validated)
    monkeypatch.setattr(ocr, "get_byok_uid", lambda: byok_uid)
    if refused:
        with pytest.raises(HTTPException):
            ocr.refuse_company_paid_ocr_embedding(
                "user-1", "embedContent", json.dumps({"taskType": "RETRIEVAL_DOCUMENT"}).encode(), MACOS
            )
    else:
        ocr.refuse_company_paid_ocr_embedding(
            "user-1", "embedContent", json.dumps({"taskType": "RETRIEVAL_DOCUMENT"}).encode(), MACOS
        )


def test_windows_document_embeddings_are_refused(company_paid):
    with pytest.raises(HTTPException) as refused:
        ocr.refuse_company_paid_ocr_embedding(
            "user-1", "batchEmbedContents", BATCH, {"X-Omi-Client-Platform": "windows"}
        )
    assert refused.value.status_code == 402


@pytest.mark.parametrize("user_agent", HEADERLESS_DESKTOP)
@pytest.mark.parametrize("platform", [{}, {"X-Omi-Client-Platform": ""}, {"X-Omi-Client-Platform": "  "}])
def test_released_desktop_without_a_platform_header_is_refused(company_paid, monkeypatch, user_agent, platform):
    headers = Headers({"User-Agent": user_agent, **platform})
    with pytest.raises(HTTPException) as refused:
        ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH, headers)
    assert refused.value.status_code == 402
    assert refused.value.detail == {"error": "plan_gated", "reason": "cloud_ocr_embedding_disabled"}

    ocr.refuse_company_paid_ocr_embedding("user-1", "embedContent", QUERY, headers)
    ocr.refuse_company_paid_ocr_embedding(ocr.RELEASE_PROBE_UID, "batchEmbedContents", BATCH, headers)
    monkeypatch.setattr(ocr, "get_byok_key", lambda _provider: "byok-key")
    monkeypatch.setattr(ocr, "has_validated_byok_keys", lambda: True)
    monkeypatch.setattr(ocr, "get_byok_uid", lambda: "user-1")
    ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH, headers)


@pytest.mark.parametrize("platform", ["MacOS", " WINDOWS "])
def test_platform_header_case_and_spacing_do_not_matter(company_paid, platform):
    with pytest.raises(HTTPException):
        ocr.refuse_company_paid_ocr_embedding(
            "user-1", "batchEmbedContents", BATCH, Headers({"x-omi-client-platform": platform})
        )


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Omi-Client-Platform": "linux"},
        {"X-Omi-Client-Platform": "linux", "User-Agent": HEADERLESS_DESKTOP[0]},
        {"User-Agent": "Dart/3.9 (dart:io)"},
        # An iPhone's native networking looks like a Mac's; the app names itself.
        {"User-Agent": HEADERLESS_DESKTOP[2], "X-App-Platform": "ios"},
        {},
    ],
)
def test_other_platform_document_embeddings_pass(company_paid, headers):
    ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH, headers)

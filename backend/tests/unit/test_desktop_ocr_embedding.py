"""Company-paid desktop OCR document embeddings stay off unless OMI_DESKTOP_OCR_EMBED_ENABLED."""

import json

import pytest
from fastapi import HTTPException

from utils.llm import desktop_ocr_embedding as ocr

BATCH = json.dumps(
    {"requests": [{"content": {"parts": [{"text": "frame"}]}, "taskType": "RETRIEVAL_DOCUMENT"}]}
).encode()


@pytest.mark.parametrize(
    ("action", "body", "document"),
    [
        ("embedContent", {"content": {}, "taskType": "RETRIEVAL_DOCUMENT"}, True),
        ("batchEmbedContents", {"requests": [{"taskType": "RETRIEVAL_DOCUMENT"}]}, True),
        # Rewind/task search queries and untyped task-dedup embeddings keep the cloud path.
        ("embedContent", {"content": {}, "taskType": "RETRIEVAL_QUERY"}, False),
        ("batchEmbedContents", {"requests": [{"content": {}}]}, False),
        (
            "batchEmbedContents",
            {"requests": [{"taskType": "RETRIEVAL_DOCUMENT"}, {"taskType": "RETRIEVAL_QUERY"}]},
            False,
        ),
        ("batchEmbedContents", {"requests": []}, False),
        ("generateContent", {"taskType": "RETRIEVAL_DOCUMENT"}, False),
    ],
)
def test_only_document_embeddings_are_ocr_indexing(action, body, document):
    assert ocr.ocr_document_embedding(action, json.dumps(body).encode()) is document
    assert ocr.ocr_document_embedding(action, b"not json") is False


@pytest.fixture
def company_paid(monkeypatch):
    monkeypatch.delenv("OMI_DESKTOP_OCR_EMBED_ENABLED", raising=False)
    monkeypatch.setattr(ocr, "get_byok_key", lambda _provider: None)


def test_company_paid_document_embedding_is_refused(company_paid):
    with pytest.raises(HTTPException) as refused:
        ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH)
    assert refused.value.status_code == 402
    assert refused.value.detail == {"error": "plan_gated", "reason": "cloud_ocr_embedding_disabled"}


def test_release_probe_and_switch_on_pass(company_paid, monkeypatch):
    ocr.refuse_company_paid_ocr_embedding(ocr.RELEASE_PROBE_UID, "batchEmbedContents", BATCH)
    monkeypatch.setenv("OMI_DESKTOP_OCR_EMBED_ENABLED", "true")
    ocr.refuse_company_paid_ocr_embedding("user-1", "batchEmbedContents", BATCH)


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
                "user-1", "embedContent", json.dumps({"taskType": "RETRIEVAL_DOCUMENT"}).encode()
            )
    else:
        ocr.refuse_company_paid_ocr_embedding(
            "user-1", "embedContent", json.dumps({"taskType": "RETRIEVAL_DOCUMENT"}).encode()
        )

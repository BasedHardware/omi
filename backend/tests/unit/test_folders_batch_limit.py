"""Unit tests for Firestore WriteBatch chunking in FirestoreFolders.reorder and reorder_folders.

Firestore limits each WriteBatch commit to 500 operations. Although the HTTP
request model (ReorderFoldersRequest) caps API calls at 100 folder IDs,
defensive chunking in FirestoreFolders.reorder keeps direct/internal callers
within 450-operation batch commits when running outside a transaction while
preserving atomic transaction writes when mutation_id is supplied.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from google.api_core.exceptions import InvalidArgument

import database.folders as folders_db


class MockWriteBatch:
    """Mock Firestore WriteBatch enforcing the 500-operation limit."""

    def __init__(self, commit_callback: Any = None) -> None:
        self.operations: list[tuple[str, Any, dict[str, Any]]] = []
        self.commit_callback = commit_callback

    def update(self, ref: Any, data: dict[str, Any]) -> None:
        self.operations.append(("update", ref, data))

    def commit(self) -> None:
        if len(self.operations) > 500:
            raise InvalidArgument(
                "400 The write batch contains too many operations. " "The maximum number of operations allowed is 500."
            )
        if self.commit_callback:
            self.commit_callback(len(self.operations))


class MockFirestoreClient:
    """Mock Firestore client tracking committed batch sizes and operations."""

    def __init__(self) -> None:
        self.batches: list[MockWriteBatch] = []
        self.committed_batch_sizes: list[int] = []

    def batch(self) -> MockWriteBatch:
        batch = MockWriteBatch(commit_callback=lambda count: self.committed_batch_sizes.append(count))
        self.batches.append(batch)
        return batch

    def collection(self, name: str) -> MagicMock:
        col = MagicMock()
        col.document.side_effect = lambda doc_id: self._doc(doc_id)
        return col

    def _doc(self, doc_id: str) -> MagicMock:
        doc = MagicMock()
        doc.id = doc_id
        doc.collection.side_effect = lambda name: self.collection(f"{doc_id}/{name}")
        return doc


def test_reorder_folders_exceeding_batch_limit_chunks_successfully(monkeypatch: Any) -> None:
    """Reordering >500 folders chunks batch writes into <=450 ops and preserves global order indices."""
    mock_client = MockFirestoreClient()
    monkeypatch.setattr(folders_db, "get_firestore_client", lambda: mock_client)

    folder_ids = [f"folder_{i}" for i in range(520)]
    result = folders_db.reorder_folders("test_uid", folder_ids)

    assert result is True
    assert mock_client.committed_batch_sizes == [450, 70]
    assert all(size <= 450 for size in mock_client.committed_batch_sizes)
    orders = [op[2]["order"] for batch in mock_client.batches for op in batch.operations]
    assert orders == list(range(520))


def test_reorder_folders_accepts_firestore_client_kwarg() -> None:
    """reorder_folders forwards firestore_client to FirestoreFolders.reorder."""
    mock_client = MockFirestoreClient()
    folder_ids = [f"folder_{i}" for i in range(520)]

    result = folders_db.reorder_folders("test_uid", folder_ids, firestore_client=mock_client)

    assert result is True
    assert mock_client.committed_batch_sizes == [450, 70]


def test_firestore_folders_reorder_under_limit_single_commit() -> None:
    """Reordering fewer than 450 folders commits all updates in a single batch."""
    mock_client = MockFirestoreClient()
    repo = folders_db.FirestoreFolders("test_uid", firestore_client=mock_client)

    folder_ids = [f"folder_{i}" for i in range(25)]
    result = repo.reorder(folder_ids)

    assert result is True
    assert mock_client.committed_batch_sizes == [25]


def test_firestore_folders_reorder_empty_list_noop() -> None:
    """Reordering an empty list succeeds without creating or committing a batch."""
    mock_client = MockFirestoreClient()
    repo = folders_db.FirestoreFolders("test_uid", firestore_client=mock_client)

    result = repo.reorder([])

    assert result is True
    assert mock_client.committed_batch_sizes == []


def test_firestore_folders_reorder_exact_boundary_chunks() -> None:
    """Reordering exactly 900 folders produces two 450-op commits with no trailing empty commit."""
    mock_client = MockFirestoreClient()
    repo = folders_db.FirestoreFolders("test_uid", firestore_client=mock_client)

    folder_ids = [f"folder_{i}" for i in range(900)]
    result = repo.reorder(folder_ids)

    assert result is True
    assert mock_client.committed_batch_sizes == [450, 450]
    orders = [op[2]["order"] for batch in mock_client.batches for op in batch.operations]
    assert orders == list(range(900))


def test_firestore_folders_reorder_in_transaction_does_not_chunk_or_call_batch(monkeypatch: Any) -> None:
    """Transactional reorder writes onto the transaction rather than splitting across batches."""
    mock_client = MockFirestoreClient()
    fake_tx = MagicMock()
    recorded_receipt: list[tuple[Any, ...]] = []
    monkeypatch.setattr(folders_db, "read_port_mutation", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        folders_db,
        "write_port_mutation",
        lambda *args, **kwargs: recorded_receipt.append(args),
    )

    repo = folders_db.FirestoreFolders("test_uid", firestore_client=mock_client, transaction=fake_tx)
    result = repo.reorder(["folder_0", "folder_1", "folder_2"], mutation_id="mut-1")

    assert result is True
    assert mock_client.batches == []
    assert fake_tx.update.call_count == 3
    assert [call.args[1]["order"] for call in fake_tx.update.call_args_list] == [0, 1, 2]
    assert len(recorded_receipt) == 1

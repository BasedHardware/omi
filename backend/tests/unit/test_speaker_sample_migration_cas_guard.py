"""CAS guard and fresh_person input tests for speaker sample migration."""

import asyncio
from datetime import datetime, timezone

import pytest
from google.cloud import firestore

from database import owner_data_registry, users as users_db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
import utils.speaker_sample_migration as migration

UID = "uid-cas"
PERSON_ID = "person-cas"
PERSON_PATH = ("users", UID, "people", PERSON_ID)
GENERATION_PATH = ("users", UID, "people_meta", "generation")
T0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 1, 10, 5, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 12, 1, 10, 10, 0, tzinfo=timezone.utc)


class _FakeEmbedding:
    def __init__(self, values):
        self._values = values

    def flatten(self):
        return self

    def tolist(self):
        return list(self._values)


def _run(coro):
    return asyncio.run(coro)


def _make_store(person_row: dict) -> StrictFirestore:
    return StrictFirestore(
        {
            ("users", UID): {"save_other_voice_profiles": True},
            PERSON_PATH: person_row,
            GENERATION_PATH: {"generation": 7},
        }
    )


def test_update_person_speech_samples_after_migration_cas_match(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["old.wav"],
            "speech_samples_version": 1,
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(users_db, "db", store)

    ok = users_db.update_person_speech_samples_after_migration(
        UID,
        PERSON_ID,
        samples=["new.wav"],
        transcripts=["hello world"],
        version=2,
        speaker_embedding=[0.25, 0.75],
        expected_updated_at=T1,
    )

    assert ok is True
    assert store.rows[PERSON_PATH]["speech_samples"] == ["new.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["hello world"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.25, 0.75]
    assert store.rows[GENERATION_PATH]["generation"] == 8


def test_update_person_speech_samples_after_migration_cas_mismatch_skips_write(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["concurrent.wav"],
            "speech_sample_transcripts": ["concurrent transcript"],
            "speech_samples_version": 3,
            "speaker_embedding": [9.9],
            "updated_at": T2,
        }
    )
    monkeypatch.setattr(users_db, "db", store)

    ok = users_db.update_person_speech_samples_after_migration(
        UID,
        PERSON_ID,
        samples=["stale.wav"],
        transcripts=["stale"],
        version=2,
        speaker_embedding=[0.1],
        expected_updated_at=T1,
    )

    assert ok is False
    assert store.rows[PERSON_PATH]["speech_samples"] == ["concurrent.wav"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [9.9]
    assert store.rows[GENERATION_PATH]["generation"] == 7


def test_update_person_speech_samples_after_migration_default_none_compat(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["one.wav"],
            "speech_samples_version": 1,
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(users_db, "db", store)

    ok = users_db.update_person_speech_samples_after_migration(
        UID,
        PERSON_ID,
        samples=["two.wav"],
        transcripts=["two"],
        version=3,
    )

    assert ok is True
    assert store.rows[PERSON_PATH]["speech_samples"] == ["two.wav"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[GENERATION_PATH]["generation"] == 8


def test_v1_to_v2_uses_fresh_person_samples_and_matches_updated_at(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["fresh.wav"],
            "speech_samples_version": 1,
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(owner_data_registry, "owner_stores", lambda: ())
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    downloaded = []

    def fake_download(path):
        downloaded.append(path)
        return b"audio-" + path.encode("utf-8")

    async def fake_verify(_audio, _rate, _expected_text=None):
        return "fresh transcript words", True, "ok"

    monkeypatch.setattr(migration, "download_sample_audio", fake_download)
    monkeypatch.setattr(migration, "verify_and_transcribe_sample", fake_verify)
    monkeypatch.setattr(migration, "extract_embedding_from_bytes", lambda _b, _n: _FakeEmbedding([0.4, 0.6]))

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_samples_version": 1,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v1_to_v2(UID, stale_person))

    assert downloaded == ["fresh.wav", "fresh.wav"]
    assert result["speech_samples"] == ["fresh.wav"]
    assert result["speech_sample_transcripts"] == ["fresh transcript words"]
    assert result["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speech_samples"] == ["fresh.wav"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 2
    assert store.rows[GENERATION_PATH]["generation"] == 8


def test_v1_to_v2_skips_overwrite_when_updated_at_changes_mid_migration(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["bad.wav", "v1.wav"],
            "speech_samples_version": 1,
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    deletions = []

    async def fake_verify(audio_bytes, _rate, _expected_text=None):
        if b"bad.wav" in audio_bytes:
            return None, False, "insufficient_words: 1/5"
        # Simulate concurrent write modifying the person while migration is in flight.
        store.rows[PERSON_PATH]["updated_at"] = T2
        store.rows[PERSON_PATH]["speech_samples"] = ["concurrent.wav"]
        store.rows[PERSON_PATH]["speech_sample_transcripts"] = ["concurrent words"]
        store.rows[PERSON_PATH]["speech_samples_version"] = 3
        store.rows[PERSON_PATH]["speaker_embedding"] = [9.9]
        return "old v1 words", True, "ok"

    monkeypatch.setattr(migration, "download_sample_audio", lambda path: path.encode("utf-8"))
    monkeypatch.setattr(migration, "verify_and_transcribe_sample", fake_verify)
    monkeypatch.setattr(migration, "extract_embedding_from_bytes", lambda _b, _n: _FakeEmbedding([0.1, 0.2]))
    monkeypatch.setattr(migration, "delete_sample_from_storage", lambda p: deletions.append(p) or True)

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_samples_version": 1,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v1_to_v2(UID, stale_person))

    assert result["speech_samples_version"] == 1
    assert deletions == []
    assert store.rows[PERSON_PATH]["speech_samples"] == ["concurrent.wav"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [9.9]
    assert store.rows[GENERATION_PATH]["generation"] == 7


def test_v2_to_v3_uses_fresh_person_samples_transcripts_and_updated_at(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["fresh.wav"],
            "speech_sample_transcripts": ["fresh transcript"],
            "speech_samples_version": 2,
            "speaker_embedding": [0.1, 0.2],
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    downloaded = []
    monkeypatch.setattr(migration, "download_sample_audio", lambda p: downloaded.append(p) or b"wav")
    monkeypatch.setattr(migration, "extract_embedding_from_bytes", lambda _b, _n: _FakeEmbedding([0.5, 0.6]))

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_sample_transcripts": ["stale transcript"],
        "speech_samples_version": 2,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v2_to_v3(UID, stale_person))

    assert downloaded == ["fresh.wav"]
    assert result["speech_samples"] == ["fresh.wav"]
    assert result["speech_sample_transcripts"] == ["fresh transcript"]
    assert result["speech_samples_version"] == 3
    assert result["speaker_embedding"] == [0.5, 0.6]
    assert store.rows[PERSON_PATH]["speech_samples"] == ["fresh.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["fresh transcript"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.5, 0.6]
    assert store.rows[GENERATION_PATH]["generation"] == 8


def test_v2_to_v3_skips_overwrite_when_updated_at_changes_mid_migration(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["v2.wav"],
            "speech_sample_transcripts": ["v2 transcript"],
            "speech_samples_version": 2,
            "speaker_embedding": [0.1, 0.2],
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))
    monkeypatch.setattr(migration, "download_sample_audio", lambda _p: b"wav")

    def fake_extract(_bytes, _name):
        # Concurrent write happened while embedding extraction ran.
        store.rows[PERSON_PATH]["updated_at"] = T2
        store.rows[PERSON_PATH]["speech_samples"] = ["new_v3.wav"]
        store.rows[PERSON_PATH]["speech_sample_transcripts"] = ["new transcript"]
        store.rows[PERSON_PATH]["speech_samples_version"] = 3
        store.rows[PERSON_PATH]["speaker_embedding"] = [9.9]
        return _FakeEmbedding([0.5, 0.6])

    monkeypatch.setattr(migration, "extract_embedding_from_bytes", fake_extract)

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_sample_transcripts": ["stale"],
        "speech_samples_version": 2,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v2_to_v3(UID, stale_person))

    assert result["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speech_samples"] == ["new_v3.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["new transcript"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [9.9]
    assert store.rows[GENERATION_PATH]["generation"] == 7


def test_v2_to_v3_respects_fresh_person_version(monkeypatch):
    monkeypatch.setattr(
        migration.users_db,
        "get_person",
        lambda _u, _p: {
            "id": PERSON_ID,
            "speech_samples": ["fresh.wav"],
            "speech_samples_version": 1,
            "updated_at": T1,
        },
    )
    monkeypatch.setattr(
        migration,
        "download_sample_audio",
        lambda _p: (_ for _ in ()).throw(AssertionError("should not download when fresh_person version < 2")),
    )

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_sample_transcripts": ["stale"],
        "speech_samples_version": 2,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v2_to_v3(UID, stale_person))

    assert result["speech_samples_version"] == 1
    assert result["speech_samples"] == ["fresh.wav"]


def test_update_person_speech_samples_after_migration_legacy_missing_updated_at_rejects_concurrent_write(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["new.wav"],
            "speech_sample_transcripts": ["new words"],
            "speech_samples_version": 3,
            "speaker_embedding": [9.9],
            "updated_at": T2,
        }
    )
    monkeypatch.setattr(users_db, "db", store)

    ok = users_db.update_person_speech_samples_after_migration(
        UID,
        PERSON_ID,
        samples=[],
        transcripts=[],
        version=2,
        speaker_embedding=None,
        expected_updated_at=None,
        expected_samples=[],
        expected_version=1,
        expected_speaker_embedding=[0.3],
    )

    assert ok is False
    assert store.rows[PERSON_PATH]["speech_samples"] == ["new.wav"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [9.9]
    assert store.rows[GENERATION_PATH]["generation"] == 7


def test_update_person_speech_samples_after_migration_rejects_sample_or_version_change_without_updated_at(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["uploaded.wav"],
            "speech_sample_transcripts": ["uploaded words"],
            "speech_samples_version": 3,
            "speaker_embedding": [0.8, 0.2],
        }
    )
    monkeypatch.setattr(users_db, "db", store)

    ok = users_db.update_person_speech_samples_after_migration(
        UID,
        PERSON_ID,
        samples=[],
        transcripts=[],
        version=2,
        speaker_embedding=None,
        expected_updated_at=None,
        expected_samples=[],
        expected_version=1,
        expected_speaker_embedding=None,
    )

    assert ok is False
    assert store.rows[PERSON_PATH]["speech_samples"] == ["uploaded.wav"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.8, 0.2]
    assert store.rows[GENERATION_PATH]["generation"] == 7


def test_v1_to_v2_uses_fresh_person_empty_samples(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": [],
            "speech_samples_version": 1,
            "speaker_embedding": [0.3] * 4,
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(owner_data_registry, "owner_stores", lambda: ())
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))
    monkeypatch.setattr(
        migration.users_db,
        "clear_person_speaker_embedding",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should use single atomic transaction")),
    )
    monkeypatch.setattr(
        migration.users_db,
        "update_person_speech_samples_version",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should use single atomic transaction")),
    )
    monkeypatch.setattr(
        migration,
        "download_sample_audio",
        lambda _p: (_ for _ in ()).throw(AssertionError("should not download stale samples")),
    )

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_samples_version": 1,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v1_to_v2(UID, stale_person))

    assert result["speech_samples_version"] == 2
    assert result["speech_sample_transcripts"] == []
    assert result["speaker_embedding"] is None
    assert store.rows[PERSON_PATH]["speech_samples"] == []
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == []
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speaker_embedding"] is firestore.DELETE_FIELD
    assert store.rows[GENERATION_PATH]["generation"] == 8
    written_txs = [tx for tx in store.transactions if tx.has_written]
    assert len(written_txs) == 1
    assert len(written_txs[0].updates) == 1


def test_v2_to_v3_uses_fresh_person_empty_samples_atomically(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": [],
            "speech_samples_version": 2,
            "speaker_embedding": [0.3] * 4,
            "updated_at": T1,
        }
    )
    monkeypatch.setattr(owner_data_registry, "owner_stores", lambda: ())
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))
    monkeypatch.setattr(
        migration.users_db,
        "clear_person_speaker_embedding",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should use single atomic transaction")),
    )
    monkeypatch.setattr(
        migration.users_db,
        "update_person_speech_samples_version",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should use single atomic transaction")),
    )

    stale_person = {
        "id": PERSON_ID,
        "speech_samples": ["stale.wav"],
        "speech_samples_version": 2,
        "updated_at": T0,
    }
    result = _run(migration.migrate_person_samples_v2_to_v3(UID, stale_person))

    assert result["speech_samples_version"] == 3
    assert result["speech_sample_transcripts"] == []
    assert result["speaker_embedding"] is None
    assert store.rows[PERSON_PATH]["speech_samples"] == []
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == []
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[PERSON_PATH]["speaker_embedding"] is firestore.DELETE_FIELD
    assert store.rows[GENERATION_PATH]["generation"] == 8
    written_txs = [tx for tx in store.transactions if tx.has_written]
    assert len(written_txs) == 1
    assert len(written_txs[0].updates) == 1


def _simulate_concurrent_upload(store: StrictFirestore, *, set_updated_at: bool = True):
    row = store.rows[PERSON_PATH]
    row["speech_samples"] = ["uploaded.wav"]
    row["speech_sample_transcripts"] = ["uploaded speech"]
    row["speech_samples_version"] = 3
    row["speaker_embedding"] = [0.7, 0.3]
    if set_updated_at:
        row["updated_at"] = T2


@pytest.mark.parametrize(
    ("initial_row", "set_updated_at"),
    [
        (
            {
                "id": PERSON_ID,
                "speech_samples": [],
                "speech_samples_version": 1,
                "speaker_embedding": [0.1, 0.2],
                "updated_at": T1,
            },
            True,
        ),
        (
            {
                "id": PERSON_ID,
                "speech_samples": [],
                "speech_samples_version": 1,
                "speaker_embedding": [0.1, 0.2],
            },
            False,
        ),
        (
            {
                "id": PERSON_ID,
                "speech_samples": [],
                "speech_samples_version": 1,
                "speaker_embedding": [0.1, 0.2],
            },
            True,
        ),
    ],
)
def test_v1_to_v2_empty_samples_preserves_concurrent_upload(monkeypatch, initial_row, set_updated_at):
    store = _make_store(initial_row)
    monkeypatch.setattr(owner_data_registry, "owner_stores", lambda: ())
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    real_update = users_db.update_person_speech_samples_after_migration

    def racing_update(*args, **kwargs):
        _simulate_concurrent_upload(store, set_updated_at=set_updated_at)
        return real_update(*args, **kwargs)

    monkeypatch.setattr(migration.users_db, "update_person_speech_samples_after_migration", racing_update)

    result = _run(migration.migrate_person_samples_v1_to_v2(UID, {"id": PERSON_ID, "speech_samples_version": 1}))

    assert result["speech_samples_version"] == 1
    assert store.rows[PERSON_PATH]["speech_samples"] == ["uploaded.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["uploaded speech"]
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.7, 0.3]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[GENERATION_PATH]["generation"] == 7


@pytest.mark.parametrize(
    ("initial_row", "set_updated_at"),
    [
        (
            {
                "id": PERSON_ID,
                "speech_samples": [],
                "speech_samples_version": 2,
                "speaker_embedding": [0.1, 0.2],
                "updated_at": T1,
            },
            True,
        ),
        (
            {
                "id": PERSON_ID,
                "speech_samples": [],
                "speech_samples_version": 2,
                "speaker_embedding": [0.1, 0.2],
            },
            False,
        ),
        (
            {
                "id": PERSON_ID,
                "speech_samples": [],
                "speech_samples_version": 2,
                "speaker_embedding": [0.1, 0.2],
            },
            True,
        ),
    ],
)
def test_v2_to_v3_empty_samples_preserves_concurrent_upload(monkeypatch, initial_row, set_updated_at):
    store = _make_store(initial_row)
    monkeypatch.setattr(owner_data_registry, "owner_stores", lambda: ())
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    real_update = users_db.update_person_speech_samples_after_migration

    def racing_update(*args, **kwargs):
        _simulate_concurrent_upload(store, set_updated_at=set_updated_at)
        return real_update(*args, **kwargs)

    monkeypatch.setattr(migration.users_db, "update_person_speech_samples_after_migration", racing_update)

    result = _run(migration.migrate_person_samples_v2_to_v3(UID, {"id": PERSON_ID, "speech_samples_version": 2}))

    assert result["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speech_samples"] == ["uploaded.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["uploaded speech"]
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.7, 0.3]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[GENERATION_PATH]["generation"] == 7


@pytest.mark.parametrize("set_updated_at", [True, False])
def test_v1_to_v2_legacy_row_without_updated_at_preserves_concurrent_upload(monkeypatch, set_updated_at):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["bad.wav", "v1.wav"],
            "speech_samples_version": 1,
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    deletions = []

    async def fake_verify(audio_bytes, _rate, _expected_text=None):
        if b"bad.wav" in audio_bytes:
            return None, False, "insufficient_words: 1/5"
        _simulate_concurrent_upload(store, set_updated_at=set_updated_at)
        return "old v1 words", True, "ok"

    monkeypatch.setattr(migration, "download_sample_audio", lambda path: path.encode("utf-8"))
    monkeypatch.setattr(migration, "verify_and_transcribe_sample", fake_verify)
    monkeypatch.setattr(migration, "extract_embedding_from_bytes", lambda _b, _n: _FakeEmbedding([0.1, 0.2]))
    monkeypatch.setattr(migration, "delete_sample_from_storage", lambda p: deletions.append(p) or True)

    result = _run(migration.migrate_person_samples_v1_to_v2(UID, {"id": PERSON_ID, "speech_samples_version": 1}))

    assert result["speech_samples_version"] == 1
    assert deletions == []
    assert store.rows[PERSON_PATH]["speech_samples"] == ["uploaded.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["uploaded speech"]
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.7, 0.3]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[GENERATION_PATH]["generation"] == 7


@pytest.mark.parametrize("set_updated_at", [True, False])
def test_v2_to_v3_legacy_row_without_updated_at_preserves_concurrent_upload(monkeypatch, set_updated_at):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": ["v2.wav"],
            "speech_sample_transcripts": ["v2 transcript"],
            "speech_samples_version": 2,
            "speaker_embedding": [0.1, 0.2],
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))
    monkeypatch.setattr(migration, "download_sample_audio", lambda _p: b"wav")

    def fake_extract(_bytes, _name):
        _simulate_concurrent_upload(store, set_updated_at=set_updated_at)
        return _FakeEmbedding([0.5, 0.6])

    monkeypatch.setattr(migration, "extract_embedding_from_bytes", fake_extract)

    result = _run(migration.migrate_person_samples_v2_to_v3(UID, {"id": PERSON_ID, "speech_samples_version": 2}))

    assert result["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speech_samples"] == ["uploaded.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["uploaded speech"]
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.7, 0.3]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 3
    assert store.rows[GENERATION_PATH]["generation"] == 7


def test_retry_after_cas_conflict_migrates_from_fresh_snapshot(monkeypatch):
    store = _make_store(
        {
            "id": PERSON_ID,
            "speech_samples": [],
            "speech_samples_version": 1,
            "speaker_embedding": [0.1, 0.2],
        }
    )
    monkeypatch.setattr(owner_data_registry, "owner_stores", lambda: ())
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(migration.users_db, "get_person", lambda _u, _p: dict(store.rows[PERSON_PATH]))

    real_update = users_db.update_person_speech_samples_after_migration
    attempts = {"count": 0}

    def update_with_first_attempt_race(*args, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            # Concurrent upload adds a v1 sample (without transcript) before cleanup commits.
            store.rows[PERSON_PATH]["speech_samples"] = ["fresh_v1.wav"]
            store.rows[PERSON_PATH]["updated_at"] = T2
        return real_update(*args, **kwargs)

    monkeypatch.setattr(
        migration.users_db, "update_person_speech_samples_after_migration", update_with_first_attempt_race
    )

    first = _run(migration.migrate_person_samples_v1_to_v2(UID, {"id": PERSON_ID, "speech_samples_version": 1}))
    assert first["speech_samples_version"] == 1
    assert store.rows[PERSON_PATH]["speech_samples"] == ["fresh_v1.wav"]

    async def fake_verify(_audio, _rate, _expected_text=None):
        return "fresh v1 transcript", True, "ok"

    monkeypatch.setattr(migration, "download_sample_audio", lambda _p: b"wav")
    monkeypatch.setattr(migration, "verify_and_transcribe_sample", fake_verify)
    monkeypatch.setattr(migration, "extract_embedding_from_bytes", lambda _b, _n: _FakeEmbedding([0.4, 0.6]))

    second = _run(migration.migrate_person_samples_v1_to_v2(UID, {"id": PERSON_ID, "speech_samples_version": 1}))
    assert second["speech_samples_version"] == 2
    assert second["speech_samples"] == ["fresh_v1.wav"]
    assert second["speech_sample_transcripts"] == ["fresh v1 transcript"]
    assert store.rows[PERSON_PATH]["speech_samples"] == ["fresh_v1.wav"]
    assert store.rows[PERSON_PATH]["speech_sample_transcripts"] == ["fresh v1 transcript"]
    assert store.rows[PERSON_PATH]["speech_samples_version"] == 2
    assert store.rows[PERSON_PATH]["speaker_embedding"] == [0.4, 0.6]
    assert store.rows[GENERATION_PATH]["generation"] == 8

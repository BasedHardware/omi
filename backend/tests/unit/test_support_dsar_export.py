import argparse
import hashlib
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from database import support_actions
from database.support_actions import ActionContext, ActionRecord
from utils.support import dsar_export

UID = "uid1234567890abcdef"
NOW = datetime(2026, 11, 20, 12, 30, 0, tzinfo=timezone.utc)
SECRET_TEXT = "my private note about [brackets] and \"quotes\" {x}"

EXPORT = {
    "profile": {"name": "Pat", "notes": SECRET_TEXT},
    "conversations": [{"id": "c1", "text": SECRET_TEXT}, {"id": "c2", "nested": [1, 2, {"a": []}]}],
    "memories": [{"content": "remember \\ this"}],
    "memory_review_data": {"memory_review_items": [], "memory_review_decisions": [{"d": 1}]},
    "task_data": {"tasks": [{"t": 1}, {"t": 2}], "task_events": [{"e": "x"}]},
    "people": [],
    "chat_messages": [{"text": "hi"}, {"text": "]"}, {"text": "}"}],
}


def _visible_export(uid, *, audio, recheck=False):
    audio.account({"uid": uid})
    for cid in (
        "conv1",
        "conv7",
        "conv_pending",
        "conv_missing_chunks",
        "conv_partial",
        "conv_prom",
        "conv_art",
        "conv_m",
        "conv_plan",
        "conv_coal",
        "conv_q",
    ):
        audio.observe({"id": cid, "status": "completed"}, whole=True)
    return iter(_export_text())


def _export_text():
    text = json.dumps(EXPORT, indent=2)
    # Chunk boundaries inside strings and escapes must not matter.
    return [text[i : i + 7] for i in range(0, len(text), 7)]


class FakeBlob:
    def __init__(self, bucket, name, data=b"", time_created=None):
        self.bucket = bucket
        self.name = name
        self.data = data
        self.size = len(data)
        self.time_created = time_created
        self.metadata = None
        self.uploads = []
        self.signed = []

    def download_as_bytes(self):
        return self.data

    def download_to_file(self, writer):
        for i in range(0, len(self.data), 3):
            writer.write(self.data[i : i + 3])

    def upload_from_filename(self, path, content_type=None, if_generation_match=None, timeout=None):
        with open(path, "rb") as handle:
            self.data = handle.read()
        self.size = len(self.data)
        self.uploads.append(
            {
                "content_type": content_type,
                "if_generation_match": if_generation_match,
                "timeout": timeout,
                "chunk_size": getattr(self, "chunk_size", None),
            }
        )

    def generate_signed_url(self, **kwargs):
        self.signed.append(kwargs)
        return f"https://signed.example/{self.name}?sig=abc"


class FakeBucket:
    def __init__(self, client, name):
        self.client = client
        self.name = name

    def blob(self, name):
        blob = FakeBlob(self, name)
        self.client.created.append(blob)
        return blob


class FakeClient:
    def __init__(self, objects, bucket_objects=None, time_created=None):
        self.objects = objects
        self.bucket_objects = bucket_objects or {}
        self.time_created = time_created
        self.created = []
        self.listed = []

    def bucket(self, name):
        return FakeBucket(self, name)

    def list_blobs(self, bucket, prefix):
        self.listed.append((bucket.name, prefix))
        source = self.bucket_objects.get(bucket.name, self.objects)
        return [
            FakeBlob(bucket, name, data, time_created=self.time_created)
            for name, data in source.items()
            if name.startswith(prefix)
        ]


class FakeCredentials:
    def __init__(self, email="support-operator@based-hardware.iam.gserviceaccount.com"):
        self.valid = True
        self.service_account_email = email
        self.token = "ya29.token"


AUDIO = {
    f"chunks/{UID}/conv1/1700000000.000.opus.enc": b"ENC:opus-bytes",
    f"chunks/{UID}/conv1/1700000001.000.bin": b"raw-pcm-bytes",
    f"chunks/{UID}/conv1/1700000002.000.batch.enc": b"ENC:pcm-batch",
    f"playback/{UID}/conv1/conversation.mp3": b"ID3mp3",
    f"playback/{UID}/conv1/conversation.unavailable": b"marker",
    "chunks/otheruid/conv9/1.bin": b"not-this-account",
}


def _decrypt(data, uid):
    assert uid == UID
    if not data.startswith(b"ENC:"):
        raise ValueError("bad tag")
    return b"PLAIN:" + data[4:]


def _args(**overrides):
    values = {"uid": UID, "approval": "note-4242", "audio": True, "url_days": 7}
    values.update(overrides)
    return argparse.Namespace(**values)


def _ctx(apply):
    return ActionContext(ticket="215123", actor="agent-a", reason="DSAR", agent="operator", apply=apply)


def _data_plane_clients(project="based-hardware", database="omi-uc1"):
    client = SimpleNamespace(project=project, _database=database, collection=MagicMock())
    client.collection.return_value.select.return_value.limit.return_value.stream.return_value = []
    return {"default": client, "customer": client, "data_plane": client}


@pytest.fixture
def seams(monkeypatch):
    monkeypatch.setenv("REDIS_DB_HOST", dsar_export.PROD_REDIS_DB_HOST)
    monkeypatch.setenv("REDIS_DB_PORT", dsar_export.PROD_REDIS_DB_PORT)
    monkeypatch.setenv("REDIS_DB_PASSWORD", "synthetic-test-password")
    client = FakeClient(dict(AUDIO))
    with patch.object(dsar_export, "_storage_client", return_value=client), patch.object(
        dsar_export, "_credentials", return_value=FakeCredentials()
    ), patch.object(dsar_export, "_export_chunks", side_effect=_visible_export), patch.object(
        dsar_export, "_decrypt_audio", side_effect=_decrypt
    ), patch.object(
        dsar_export, "_now", return_value=NOW
    ), patch.object(
        dsar_export, "private_archive_bucket", return_value="omi-private-cloud-sync"
    ), patch.object(
        dsar_export, "_export_firestore_clients", return_value=_data_plane_clients()
    ):
        yield client


def _uploaded(client):
    uploaded = [blob for blob in client.created if blob.uploads]
    assert len(uploaded) == 1
    return uploaded[0]


def test_section_counter_matches_json_structure():
    counter = dsar_export.SectionCounter()
    for chunk in _export_text():
        counter.feed(chunk)
    assert counter.counts == {
        "profile": 1,
        "conversations": 2,
        "memories": 1,
        "memory_review_data": {"memory_review_items": 0, "memory_review_decisions": 1},
        "task_data": {"tasks": 2, "task_events": 1},
        "people": 0,
        "chat_messages": 3,
    }
    assert dsar_export._section_totals(counter.counts)["task_data"] == 3


def test_section_counter_ignores_scalars_and_empty_objects():
    counter = dsar_export.SectionCounter()
    counter.feed('{"profile": {}, "a": [], "jit_data": {}, "export_complete": true}')
    # An object with no arrays inside is one record (an empty profile still exists).
    assert counter.counts == {"profile": 1, "a": 0, "jit_data": 1}


def test_profile_with_array_fields_is_one_record():
    counter = dsar_export.SectionCounter()
    counter.feed('{"profile": {"platforms_used": ["ios", "macos"], "name": "x"}, "memories": [{}]}')
    assert counter.counts == {"profile": 1, "memories": 1}


def test_dry_run_writes_nothing(seams):
    record = ActionRecord(action_id="a1")
    result = dsar_export.export(_args(), _ctx(apply=False), record)

    assert seams.created == []  # no blob handle was even created for writing
    assert result["dry_run"] is True
    assert result["sections"]["conversations"] == 2
    assert result["sections"]["task_data"] == 3
    assert result["audio_objects"] == 4  # marker file and other account excluded
    assert result["audio_stored_bytes"] == sum(
        len(data) for name, data in AUDIO.items() if UID in name and not name.endswith(".unavailable")
    )
    assert record.after_digest is None
    assert record.summary["dry_run"] is True
    assert record.summary["approval"] == "note-4242"
    assert ("omi-private-cloud-sync", f"chunks/{UID}/") in seams.listed
    assert ("omi-private-cloud-sync", f"playback/{UID}/") in seams.listed


def test_apply_uploads_with_generation_precondition_and_signs(seams):
    record = ActionRecord(action_id="a2")
    result = dsar_export.export(_args(url_days=3), _ctx(apply=True), record)

    blob = _uploaded(seams)
    assert blob.bucket.name == "based-hardware-privacy-exports"
    assert blob.name == f"215123/{UID[:6]}-20261120T123000Z.zip"
    assert blob.uploads == [
        {
            "content_type": "application/zip",
            "if_generation_match": 0,
            "timeout": dsar_export.UPLOAD_TIMEOUT_SECONDS,
            "chunk_size": dsar_export.UPLOAD_CHUNK_BYTES,
        }
    ]
    assert blob.signed == [
        {
            "version": "v4",
            "expiration": timedelta(days=3),
            "method": "GET",
            "service_account_email": "support-operator@based-hardware.iam.gserviceaccount.com",
            "access_token": "ya29.token",
        }
    ]
    zip_sha = hashlib.sha256(blob.data).hexdigest()
    assert result["object"] == f"gs://based-hardware-privacy-exports/{blob.name}"
    assert result["zip_sha256"] == zip_sha
    assert result["zip_bytes"] == len(blob.data)
    assert result["signed_url"].startswith("https://signed.example/")
    assert result["url_expires_at"] == (NOW + timedelta(days=3)).isoformat()
    assert result["audio_objects"] == 4
    assert result["sections"]["chat_messages"] == 3
    assert record.after_digest == zip_sha
    assert record.summary["zip_bytes"] == len(blob.data)
    assert record.summary["url_days"] == 3


def test_manifest_matches_every_file_and_audio_is_decrypted(seams):
    dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="a3"))
    archive = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data))

    names = set(archive.namelist())
    assert names == {
        "export.json",
        "README.txt",
        "MANIFEST.sha256",
        "audio/audio_manifest.json",
        "audio/chunks/conv1/1700000000.000.opus",
        "audio/chunks/conv1/1700000001.000.bin",
        "audio/chunks/conv1/1700000002.000.batch.bin",
        "audio/playback/conv1/conversation.mp3",
    }
    manifest = {}
    for line in archive.read("MANIFEST.sha256").decode().splitlines():
        sha, name = line.split("  ", 1)
        manifest[name] = sha
    assert set(manifest) == names - {"MANIFEST.sha256"}
    for name, sha in manifest.items():
        assert hashlib.sha256(archive.read(name)).hexdigest() == sha

    audio_manifest = json.loads(archive.read("audio/audio_manifest.json"))
    assert audio_manifest["schema_version"] == "dsar_audio_manifest.v1"
    assert audio_manifest["generated_at_utc"] == "2026-11-20T12:30:00Z"
    assert audio_manifest["total_files"] == 4
    by_path = {entry["archive_path"]: entry for entry in audio_manifest["entries"]}
    assert by_path["audio/chunks/conv1/1700000000.000.opus"]["captured_at_utc"] == "2023-11-14T22:13:20Z"
    assert by_path["audio/chunks/conv1/1700000000.000.opus"]["timestamp_source"] == "chunk_filename_epoch"
    assert by_path["audio/chunks/conv1/1700000000.000.opus"]["decrypted"] is True
    assert by_path["audio/chunks/conv1/1700000000.000.opus"]["conversation_id"] == "conv1"
    assert by_path["audio/playback/conv1/conversation.mp3"]["category"] == "playback"

    assert json.loads(archive.read("export.json")) == EXPORT
    assert archive.read("audio/chunks/conv1/1700000000.000.opus") == b"PLAIN:opus-bytes"
    assert archive.read("audio/chunks/conv1/1700000001.000.bin") == b"raw-pcm-bytes"
    readme = archive.read("README.txt").decode()
    assert "Your voice profile is not included in this archive." in readme
    assert "Voice samples from other people's profiles are not included." in readme
    assert "Generated at (UTC): 2026-11-20T12:30:00Z" in readme
    assert "audio/audio_manifest.json" in readme
    assert "Decrypted objects: 2" in readme
    assert "Not included:" in readme
    assert "derived audio" in readme
    # Nothing live-capture was skipped, so the README claims no raw-live copy was left out.
    assert "raw-live" not in readme
    assert "legal preservation" not in readme


RAW_LIVE_UNLINKED = f"raw-live/{UID}/unlinked/1/0/sess/0/digest1.bin"


def _zip(seams, action_id):
    dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id=action_id))
    return zipfile.ZipFile(io.BytesIO(_uploaded(seams).data))


def test_unlinked_audio_is_counted_but_not_exported(seams):
    seams.objects.clear()
    seams.objects[RAW_LIVE_UNLINKED] = b"pcm-only-copy"

    for apply in (False, True):
        rec = ActionRecord(action_id="unlinked")
        result = dsar_export.export(_args(), _ctx(apply=apply), rec)
        assert rec.summary["audio_omitted"] == result["audio_omitted"] == 1
        assert rec.summary["audio_omitted_unrecognized"] == result["audio_omitted_reasons"]["unrecognized"]
        assert result["audio_omitted_reasons"]["unrecognized"] == 1
        assert result["audio_review_required"]
        if apply:
            assert result["signed_url"] is None and result["url_expires_at"] is None
        assert result["audio_objects"] == 0
    archive = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data))
    assert "Excluded 1 audio" in archive.read("README.txt").decode()
    assert b"could not verify its owner and conversation" in archive.read("README.txt")
    assert not json.loads(archive.read("audio/audio_manifest.json"))["entries"]
    assert not any("unlinked" in path for path in archive.namelist())


def test_encrypted_raw_live_and_audio_outbox_are_decrypted(seams):
    seams.objects.clear()
    # Production custody names are <digest>.bin.enc.
    seams.objects[f"raw-live/{UID}/conv7/1/0/sess/0/digest2.bin.enc"] = b"ENC:live"
    seams.objects[f"audio-outbox/{UID}/conv7/receipt.bin.enc"] = b"ENC:outbox"

    archive = _zip(seams, "a-raw-2")

    assert b"audio linked to eligible conversations" in archive.read("README.txt")
    assert archive.read("audio/raw-live/conv7/1/0/sess/0/digest2.bin") == b"PLAIN:live"
    assert archive.read("audio/audio-outbox/conv7/receipt.bin") == b"PLAIN:outbox"
    by_path = {e["archive_path"]: e for e in json.loads(archive.read("audio/audio_manifest.json"))["entries"]}
    assert by_path["audio/audio-outbox/conv7/receipt.bin"]["category"] == "audio-outbox"
    assert by_path["audio/raw-live/conv7/1/0/sess/0/digest2.bin"]["conversation_id"] == "conv7"


def test_raw_live_is_exported_even_when_chunks_exist_for_its_conversation(seams):
    # A chunk can cover only part of a pack's samples, so the pack is never skipped.
    seams.objects[f"raw-live/{UID}/conv1/1/0/sess/0/digest3.bin"] = b"longer-than-the-chunks"

    archive = _zip(seams, "a-raw-3")

    assert archive.read("audio/raw-live/conv1/1/0/sess/0/digest3.bin") == b"longer-than-the-chunks"
    assert archive.read("audio/chunks/conv1/1700000001.000.bin") == b"raw-pcm-bytes"


def test_regional_raw_live_is_exported_when_the_private_bucket_has_none(seams, monkeypatch):
    seams.objects.clear()
    monkeypatch.setenv("BUCKET_AUDIO_CANONICAL_REGIONAL", "omi-audio-regional")
    seams.bucket_objects["omi-private-cloud-sync"] = {}
    seams.bucket_objects["omi-audio-regional"] = {RAW_LIVE_UNLINKED.replace("/unlinked/", "/conv1/"): b"regional-pcm"}

    archive = _zip(seams, "a-raw-4")

    assert archive.read("audio/raw-live/conv1/1/0/sess/0/digest1.bin") == b"regional-pcm"
    assert ("omi-audio-regional", f"raw-live/{UID}/") in seams.listed


def test_signing_failure_uploads_nothing(seams, monkeypatch):
    def refuse(self, **kwargs):
        raise RuntimeError("signBlob denied")

    monkeypatch.setattr(FakeBlob, "generate_signed_url", refuse)
    with pytest.raises(RuntimeError):
        dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="a6"))
    assert not [blob for blob in seams.created if blob.uploads]


def test_conversation_wav_recordings_are_exported(seams):
    seams.objects[f"{UID}/conv1.wav"] = b"RIFF-wav"
    dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="a5"))
    archive = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data))
    assert archive.read("audio/recordings/conv1.wav") == b"RIFF-wav"
    assert ("memories-recordings", f"{UID}/") in seams.listed


def test_undecryptable_object_is_kept_and_flagged(seams):
    seams.objects[f"chunks/{UID}/conv1/1700000003.000.enc"] = b"garbage"
    result = dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="a4"))
    archive = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data))

    assert archive.read("audio/chunks/conv1/1700000003.000.enc") == b"garbage"
    assert "audio/chunks/conv1/1700000003.000.enc" in archive.read("README.txt").decode()
    assert result["audio_undecryptable"] == 1


def test_no_audio_excludes_audio(seams):
    result = dsar_export.export(_args(audio=False), _ctx(apply=True), ActionRecord(action_id="a5"))
    archive = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data))
    assert not [name for name in archive.namelist() if name.startswith("audio/")]
    assert seams.listed == []
    assert result["audio_objects"] == 0


@pytest.mark.parametrize("approval", ["", "   ", None])
def test_missing_approval_fails_before_any_read(seams, approval):
    with patch.object(dsar_export, "_export_chunks") as export_chunks:
        with pytest.raises(dsar_export.DsarExportError, match="approval"):
            dsar_export.export(_args(approval=approval), _ctx(apply=True), ActionRecord(action_id="a6"))
    export_chunks.assert_not_called()
    assert seams.created == []


@pytest.mark.parametrize("days", [8, 0, 30])
def test_url_days_out_of_range_refused(seams, days):
    with pytest.raises(dsar_export.DsarExportError, match="url-days"):
        dsar_export.export(_args(url_days=days), _ctx(apply=True), ActionRecord(action_id="a7"))
    assert seams.created == []


def _parser():
    parser = argparse.ArgumentParser()
    dsar_export.register(parser.add_subparsers(dest="group", required=True))
    return parser


def test_cli_parsing_and_refusals():
    args = _parser().parse_args(["dsar", "export", UID, "--approval", "n1", "--no-audio"])
    assert (args.action, args.handler, args.audio, args.url_days) == ("export", dsar_export.export, False, 7)
    with pytest.raises(SystemExit):
        _parser().parse_args(["dsar", "export", UID])
    with pytest.raises(SystemExit):
        _parser().parse_args(["dsar", "export", UID, "--approval", "n1", "--url-days", "8"])


def test_credentials_that_cannot_sign_fail_before_export(seams):
    with patch.object(dsar_export, "_credentials", return_value=FakeCredentials(email=None)), patch.object(
        dsar_export, "_export_chunks"
    ) as export_chunks:
        with pytest.raises(dsar_export.DsarExportError, match="signBlob"):
            dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="a8"))
    export_chunks.assert_not_called()
    assert seams.created == []


def test_summary_is_content_free(seams):
    record = ActionRecord(action_id="a9")
    result = dsar_export.export(_args(), _ctx(apply=True), record)

    serialized = json.dumps(record.summary)
    for forbidden in (result["signed_url"], "signed.example", UID, UID[:6], "Pat", "brackets", "PLAIN", "ya29"):
        assert forbidden not in serialized
    # Every value survives the audit layer as-is (flat scalars, no digests).
    assert support_actions._content_free_summary(record.summary) == record.summary
    assert record.summary["approval"] == "note-4242"
    assert record.summary["audio_objects"] == 4
    assert record.summary["section_conversations"] == 2
    assert {"sections", "section_records", "zip_bytes", "url_days"} <= set(record.summary)


def test_module_imports_need_no_encryption_secret():
    # utils.encryption raises at import without ENCRYPTION_SECRET; hold, retention and
    # account commands load this module through the CLI and must not need the secret.
    import ast
    import pathlib
    from utils.support import dsar_export_audio

    for mod in (dsar_export, dsar_export_audio):
        tree = ast.parse(pathlib.Path(mod.__file__).read_text())
        top = {node.module for node in tree.body if isinstance(node, ast.ImportFrom)}
        top |= {alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names}
        assert not top & {
            "utils",
            "utils.encryption",
            "services.users.data_export",
            "database.chat",
            "database.batch_pipeline_staging",
        }


@pytest.mark.parametrize(
    "project, database",
    [("based-hardware-dev", "(default)"), ("based-hardware", "(default)"), ("based-hardware-dev", "omi-uc1")],
)
@pytest.mark.parametrize("apply", [False, True])
def test_export_refuses_a_client_outside_the_customer_data_plane(seams, project, database, apply):
    clients = {**_data_plane_clients(), "default": SimpleNamespace(project=project, _database=database)}
    with patch.object(dsar_export, "_export_firestore_clients", return_value=clients), patch.object(
        dsar_export, "_export_chunks"
    ) as export_chunks, patch.object(dsar_export, "_storage_client") as storage_client:
        with pytest.raises(dsar_export.DsarExportError, match="customer data plane"):
            dsar_export.export(_args(), _ctx(apply), ActionRecord(action_id="a"))
    export_chunks.assert_not_called()
    storage_client.assert_not_called()


def test_unresolvable_data_plane_refuses_before_any_read(seams):
    with patch.object(dsar_export, "_export_firestore_clients", side_effect=RuntimeError("no project")), patch.object(
        dsar_export, "_export_chunks"
    ) as export_chunks:
        with pytest.raises(dsar_export.DsarExportError, match="could not be resolved"):
            dsar_export.export(_args(), _ctx(False), ActionRecord(action_id="a"))
    export_chunks.assert_not_called()


@pytest.mark.parametrize(
    "host, port",
    [
        ("", "13151"),
        ("localhost", "6379"),
        ("redis-10797.c62.us-east-1-4.ec2.redns.redis-cloud.com", "10797"),
        (dsar_export.PROD_REDIS_DB_HOST, "6379"),
    ],
)
@pytest.mark.parametrize("apply", [False, True])
def test_export_refuses_nonproduction_redis_target(seams, monkeypatch, host, port, apply):
    # Regression (SCA-8468 F3): a dev/default Redis would silently export an empty plugin section.
    monkeypatch.setenv("REDIS_DB_HOST", host)
    monkeypatch.setenv("REDIS_DB_PORT", port)
    with patch.object(dsar_export, "_export_chunks") as export_chunks, patch.object(
        dsar_export, "_storage_client"
    ) as storage_client, pytest.raises(dsar_export.DsarExportError, match="production plugins Redis"):
        dsar_export.export(_args(audio=False), _ctx(apply), ActionRecord(action_id="a"))
    export_chunks.assert_not_called()
    storage_client.assert_not_called()
    assert seams.created == []


@pytest.mark.parametrize("apply", [False, True])
def test_export_refuses_missing_redis_password(seams, monkeypatch, apply):
    monkeypatch.delenv("REDIS_DB_PASSWORD")
    with patch.object(dsar_export, "_export_chunks") as export_chunks, patch.object(
        dsar_export, "_storage_client"
    ) as storage_client, pytest.raises(dsar_export.DsarExportError, match="REDIS_DB_PASSWORD must be set"):
        dsar_export.export(_args(audio=False), _ctx(apply), ActionRecord(action_id="a"))
    export_chunks.assert_not_called()
    storage_client.assert_not_called()
    assert seams.created == []


def test_export_reports_the_verified_data_plane(seams):
    result = dsar_export.export(_args(), _ctx(False), ActionRecord(action_id="a"))
    assert result["data_plane"] == {
        "default": "based-hardware/omi-uc1",
        "customer": "based-hardware/omi-uc1",
        "data_plane": "based-hardware/omi-uc1",
    }


def _seal_omibp1(
    key: bytes,
    body: bytes,
    *,
    uid: str,
    namespace: str,
    segment_id: str,
    capture_at,
    duration_seconds,
    unit_kind: str = "conversation",
    conversation_id=None,
    protection: str = "enhanced",
    privacy_generation: int = 1,
    shadow: bool = False,
) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    identity = {
        "version": 1,
        "namespace": namespace,
        "owner_id": uid,
        "segment_id": segment_id,
        "capture_at": capture_at,
        "duration_seconds": duration_seconds,
        "unit_kind": unit_kind,
        "conversation_id": conversation_id,
        "kind": "audio",
        "protection": protection,
        "privacy_generation": privacy_generation,
        "audio_uri": "",
    }
    if shadow:
        identity["shadow"] = True
    aad = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    nonce = b"\x01" * 12
    return b"OMIBP1" + nonce + AESGCM(key).encrypt(nonce, body, aad)


def _seal_session_staging(key: bytes, body: bytes, *, segment_id: str) -> bytes:
    import base64

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = b"\x02" * 12
    plain = f"audio:{segment_id}:".encode() + body
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plain, None))


class _FakeSnap:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, store, path):
        self._store = store
        self._path = path
        self.id = path.rsplit("/", 1)[-1]

    def get(self, field_paths=None):
        row = self._store.get(self._path)
        if field_paths is not None and row is not None:
            row = {k: v for k, v in row.items() if k in field_paths}
        return _FakeSnap(self.id, row)


class _FakeQuery:
    def __init__(self, docs):
        self._docs = docs

    def order_by(self, field):
        return self

    def limit(self, n):
        return _FakeQuery(self._docs[:n])

    def start_after(self, doc):
        return _FakeQuery([])

    def stream(self):
        return iter(self._docs)


class _FakeColRef:
    def __init__(self, store, path):
        self._store = store
        self._path = path

    def document(self, doc_id):
        return _FakeDocRef(self._store, f"{self._path}/{doc_id}")

    def select(self, fields):
        assert fields == []
        return self.order_by("__name__")

    def order_by(self, field):
        prefix = f"{self._path}/"
        docs = [
            _FakeSnap(k[len(prefix) :], v)
            for k, v in sorted(self._store.items())
            if k.startswith(prefix) and "/" not in k[len(prefix) :]
        ]
        return _FakeQuery(docs)


class _FakeFirestore:
    def __init__(self, docs):
        self.project = "based-hardware"
        self._database = "omi-uc1"
        self._docs = docs

    def document(self, path):
        return _FakeDocRef(self._docs, path)

    def collection(self, path):
        return _FakeColRef(self._docs, path)

    def get_all(self, refs, field_paths=None):
        return [ref.get(field_paths=field_paths) for ref in refs]


def test_staging_audio_decryption_dedup_session_staging_and_speech_profile(monkeypatch):
    import base64
    import struct

    from utils.support import dsar_export_audio

    monkeypatch.setenv("REDIS_DB_HOST", dsar_export.PROD_REDIS_DB_HOST)
    monkeypatch.setenv("REDIS_DB_PORT", dsar_export.PROD_REDIS_DB_PORT)
    monkeypatch.setenv("REDIS_DB_PASSWORD", "synthetic-test-password")

    owner_key = hashlib.sha256(UID.encode()).hexdigest()
    aes_key = b"\x42" * 32
    wav_ready = b"RIFF\x24\x00\x00\x00WAVEfmt-ready"
    wav_unmatched = b"RIFF\x24\x00\x00\x00WAVEfmt-unmatched"
    wav_adjacent = b"RIFF\x24\x00\x00\x00WAVEfmt-adjacent"
    wav_gap = b"RIFF\x24\x00\x00\x00WAVEfmt-gap"
    wav_pending_proj = b"RIFF\x24\x00\x00\x00WAVEfmt-pending-proj"
    wav_partial_slice = b"RIFF\x24\x00\x00\x00WAVEfmt-partial-slice"
    wav_promoted = b"RIFF\x24\x00\x00\x00WAVEfmt-promoted"
    wav_art = b"RIFF\x24\x00\x00\x00WAVEfmt-art"
    wav_coalesced = b"RIFF\x24\x00\x00\x00WAVEfmt-coalesced"
    wav_session = b"RIFF\x24\x00\x00\x00WAVEfmt-session"
    wav_speech = b"RIFF\x24\x00\x00\x00WAVEfmt-speech"

    ns = "batch_pipeline_prod"
    staging_bucket = "based-hardware-batch-pipeline-staging"
    p_ready = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_ready/aaaa1111aaaa1111aaaa1111aaaa1111.enc"
    p_dup = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_dup/bbbb2222bbbb2222bbbb2222bbbb2222.enc"
    p_unmatched = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_unmatched/cccc3333cccc3333cccc3333cccc3333.enc"
    p_adjacent = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_adjacent/dddd4444dddd4444dddd4444dddd4444.enc"
    p_gap = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_gap/dddd5555dddd5555dddd5555dddd5555.enc"
    p_pending_proj = (
        f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_pending_proj/dddd6666dddd6666dddd6666dddd6666.enc"
    )
    p_partial = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_partial/dddd7777dddd7777dddd7777dddd7777.enc"
    p_promoted = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_promoted/dddd8888dddd8888dddd8888dddd8888.enc"
    p_art = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_art/eeee5555eeee5555eeee5555eeee5555.enc"
    p_manifest = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_manifest/ffff6666ffff6666ffff6666ffff6666.enc"
    p_plan = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_plan/ffff7777ffff7777ffff7777ffff7777.enc"
    p_coalesced = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_coalesced/ffff8888ffff8888ffff8888ffff8888.enc"
    p_corrupt = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg_corrupt/00007777000077770000777700007777.enc"
    ss_seg = "a" * 64
    p_session = f"batch-pipeline/{ns}/session-staging/owners/{owner_key}/{ss_seg}/audio"

    art_uri = f"gs://{staging_bucket}/{p_art}"
    art_doc_id = hashlib.sha256(f"seg_art\0{art_uri}".encode()).hexdigest()
    plan_uri = f"gs://{staging_bucket}/{p_plan}"
    plan_doc_id = hashlib.sha256(f"seg_plan\0{plan_uri}".encode()).hexdigest()
    coal_uri = f"gs://{staging_bucket}/{p_coalesced}"
    coal_doc_id = hashlib.sha256(f"seg_coalesced\0{coal_uri}".encode()).hexdigest()
    prom_uri = f"gs://{staging_bucket}/{p_promoted}"
    prom_doc_id = hashlib.sha256(f"seg_promoted\0{prom_uri}".encode()).hexdigest()

    fs = _FakeFirestore(
        {
            f"users/{UID}": {"time_zone": "America/Los_Angeles", "data_protection_level": "enhanced"},
            f"users/{UID}/conversations/conv1": {"started_at": datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)},
            f"{ns}_jobs/seg_ready": {
                "state": "result_ready",
                "merge_pending": True,
                "capture_at": 1700001000.5,
                "duration_seconds": 30.0,
                "unit_kind": "conversation",
                "conversation_id": "conv_pending",
                "privacy_generation": 2,
            },
            # Committed + projection completed + fully covered by 1700000000.000-1700000060.000.batch.enc -> DEDUPED!
            f"{ns}_jobs/seg_dup": {
                "state": "committed",
                "capture_at": 1700000001.0,
                "duration_seconds": 30.0,
                "unit_kind": "conversation",
                "conversation_id": "conv1",
                "privacy_generation": 2,
            },
            f"{ns}_results/seg_dup": {"projection_state": "completed"},
            # Committed but conversation has NO chunks -> INCLUDED!
            f"{ns}_jobs/seg_unmatched": {
                "state": "committed",
                "capture_at": 1700002000.0,
                "duration_seconds": 25.0,
                "unit_kind": "conversation",
                "conversation_id": "conv_missing_chunks",
                "privacy_generation": 2,
            },
            f"{ns}_results/seg_unmatched": {"projection_state": "completed"},
            # P0 counterexample 1: adjacent disjoint 60s unit [1700000060, 1700000120) -> INCLUDED!
            f"{ns}_jobs/seg_adjacent": {
                "state": "committed",
                "capture_at": 1700000060.0,
                "duration_seconds": 60.0,
                "unit_kind": "conversation",
                "conversation_id": "conv1",
                "privacy_generation": 2,
            },
            f"{ns}_results/seg_adjacent": {"projection_state": "completed"},
            # P0 counterexample 2: 1-hour unit with interior gap -> INCLUDED!
            f"{ns}_jobs/seg_gap": {
                "state": "committed",
                "capture_at": 1700000000.0,
                "duration_seconds": 3600.0,
                "unit_kind": "conversation",
                "conversation_id": "conv1",
                "privacy_generation": 2,
            },
            f"{ns}_results/seg_gap": {"projection_state": "completed"},
            # P0 counterexample 3: committed but projection_state='pending' -> INCLUDED!
            f"{ns}_jobs/seg_pending_proj": {
                "state": "committed",
                "capture_at": 1700000001.0,
                "duration_seconds": 30.0,
                "unit_kind": "conversation",
                "conversation_id": "conv1",
                "privacy_generation": 2,
            },
            f"{ns}_results/seg_pending_proj": {"projection_state": "pending"},
            # P0 counterexample 4: committed+completed but chunk in conv_partial is only a 2s survivor slice -> INCLUDED!
            f"{ns}_jobs/seg_partial": {
                "state": "committed",
                "capture_at": 1700008000.0,
                "duration_seconds": 60.0,
                "unit_kind": "conversation",
                "conversation_id": "conv_partial",
                "privacy_generation": 2,
            },
            f"{ns}_results/seg_partial": {"projection_state": "completed"},
            # P1-3: promoted invalid-clock job (original capture_at in invalid_capture_at, artifact has privacy_gen=1).
            f"{ns}_jobs/seg_promoted": {
                "state": "result_ready",
                "capture_at": 1700009999.0,
                "invalid_capture_at": 1600000000.0,
                "duration_seconds": 20.0,
                "unit_kind": "conversation",
                "conversation_id": "conv_prom",
                "privacy_generation": 3,
            },
            f"{ns}_artifacts/{prom_doc_id}": {
                "capture_at": 1600000000.0,
                "duration_seconds": 20.0,
                "conversation_ids": ["conv_prom"],
                "privacy_generation": 1,
            },
            # Artifact-only segment (no job doc).
            f"{ns}_artifacts/{art_doc_id}": {
                "capture_at": 1700003000,
                "duration_seconds": 15,
                "conversation_ids": ["conv_art"],
                "privacy_generation": 2,
            },
            # OMIRECORD1 manifest -> skipped.
            f"{ns}_jobs/seg_manifest": {
                "state": "result_ready",
                "capture_at": 1700004000.0,
                "duration_seconds": 10.0,
                "unit_kind": "conversation",
                "conversation_id": "conv_m",
                "privacy_generation": 2,
            },
            # P1-2: stage_record_plan continuation JSON (capture_at=0, duration_seconds=1) -> decrypted & skipped!
            f"{ns}_artifacts/{plan_doc_id}": {
                "capture_at": None,
                "duration_seconds": 1,
                "conversation_ids": ["conv_plan"],
                "privacy_generation": 2,
            },
            # P1-2: upload_coalescing bundle -> unpacked to audio only, stripping internal `arguments`!
            f"{ns}_artifacts/{coal_doc_id}": {
                "capture_at": 1700006000.0,
                "duration_seconds": 12.0,
                "conversation_ids": ["conv_coal"],
                "privacy_generation": 2,
            },
            f"{ns}_jobs/seg_corrupt": {
                "state": "result_ready",
                "capture_at": 1700005000.0,
                "duration_seconds": 12.0,
                "unit_kind": "conversation",
                "conversation_id": "conv_q",
                "privacy_generation": 2,
            },
        }
    )

    # 2-second Omi-framed Opus header (packet_count=100, pcm_bytes=64000 = 2s).
    two_sec_opus = struct.pack("<II", 100, 64000) + b"opus-frame"
    primary_objects = {
        f"chunks/{UID}/conv1/1700000000.567-1700000060.000.batch.enc": b"ENC:batch-range",
        f"chunks/{UID}/conv1/1700003595-1700003600.batch.enc": b"ENC:int-range",
        f"chunks/{UID}/conv_partial/1700008000.000.opus.enc": b"ENC:" + two_sec_opus,
        f"chunks/{UID}/cap-held/cap123.opus.enc": b"ENC:cap-held-audio",
        f"chunks/{UID}/cap-held/cap123.deadbeef.metadata.enc": b"not-audio-metadata",
        f"playback/{UID}/conv1/conversation.mp3": b"ID3mp3",
    }

    coalesced_json = json.dumps(
        {
            "files": [{"name": "chunk.wav", "body": base64.b64encode(wav_coalesced).decode("ascii")}],
            "arguments": {"lane": "backfill", "secret_internal_kwarg": "MUST_NOT_LEAK"},
        }
    ).encode("utf-8")

    bucket_objects = {
        "omi-private-cloud-sync": primary_objects,
        "memories-recordings": {},
        staging_bucket: {
            p_ready: _seal_omibp1(
                aes_key,
                wav_ready,
                uid=UID,
                namespace=ns,
                segment_id="seg_ready",
                capture_at=1700001000.5,
                duration_seconds=30.0,
                conversation_id="conv_pending",
                privacy_generation=2,
            ),
            p_dup: _seal_omibp1(
                aes_key,
                b"RIFF\x24\x00\x00\x00WAVEfmt-dup",
                uid=UID,
                namespace=ns,
                segment_id="seg_dup",
                capture_at=1700000001.0,
                duration_seconds=30.0,
                conversation_id="conv1",
                privacy_generation=2,
            ),
            p_unmatched: _seal_omibp1(
                aes_key,
                wav_unmatched,
                uid=UID,
                namespace=ns,
                segment_id="seg_unmatched",
                capture_at=1700002000.0,
                duration_seconds=25.0,
                conversation_id="conv_missing_chunks",
                privacy_generation=2,
            ),
            p_adjacent: _seal_omibp1(
                aes_key,
                wav_adjacent,
                uid=UID,
                namespace=ns,
                segment_id="seg_adjacent",
                capture_at=1700000060.0,
                duration_seconds=60.0,
                conversation_id="conv1",
                privacy_generation=2,
            ),
            p_gap: _seal_omibp1(
                aes_key,
                wav_gap,
                uid=UID,
                namespace=ns,
                segment_id="seg_gap",
                capture_at=1700000000.0,
                duration_seconds=3600.0,
                conversation_id="conv1",
                privacy_generation=2,
            ),
            p_pending_proj: _seal_omibp1(
                aes_key,
                wav_pending_proj,
                uid=UID,
                namespace=ns,
                segment_id="seg_pending_proj",
                capture_at=1700000001.0,
                duration_seconds=30.0,
                conversation_id="conv1",
                privacy_generation=2,
            ),
            p_partial: _seal_omibp1(
                aes_key,
                wav_partial_slice,
                uid=UID,
                namespace=ns,
                segment_id="seg_partial",
                capture_at=1700008000.0,
                duration_seconds=60.0,
                conversation_id="conv_partial",
                privacy_generation=2,
            ),
            p_promoted: _seal_omibp1(
                aes_key,
                wav_promoted,
                uid=UID,
                namespace=ns,
                segment_id="seg_promoted",
                capture_at=1600000000.0,
                duration_seconds=20.0,
                conversation_id="conv_prom",
                privacy_generation=1,
            ),
            p_art: _seal_omibp1(
                aes_key,
                wav_art,
                uid=UID,
                namespace=ns,
                segment_id="seg_art",
                capture_at=1700003000,
                duration_seconds=15,
                unit_kind="capture_span",
                conversation_id="conv_art",
                privacy_generation=2,
            ),
            p_manifest: _seal_omibp1(
                aes_key,
                b'OMIRECORD1\n{"references": []}',
                uid=UID,
                namespace=ns,
                segment_id="seg_manifest",
                capture_at=1700004000.0,
                duration_seconds=10.0,
                conversation_id="conv_m",
                privacy_generation=2,
            ),
            p_plan: _seal_omibp1(
                aes_key,
                b'{"version":1,"fingerprint":"fp1","units":[[10,20,[{"bucket":"omi-private-cloud-sync"}]]]}',
                uid=UID,
                namespace=ns,
                segment_id="seg_plan",
                capture_at=0,
                duration_seconds=1,
                conversation_id="conv_plan",
                privacy_generation=2,
            ),
            p_coalesced: _seal_omibp1(
                aes_key,
                coalesced_json,
                uid=UID,
                namespace=ns,
                segment_id="seg_coalesced",
                capture_at=1700006000.0,
                duration_seconds=12.0,
                conversation_id="conv_coal",
                privacy_generation=2,
            ),
            p_corrupt: b"OMIBP1" + b"\x00" * 40,
            p_session: _seal_session_staging(aes_key, wav_session, segment_id=ss_seg),
        },
        "speech-profiles": {
            f"{UID}/speech_profile.wav": wav_speech,
        },
    }
    client = FakeClient(primary_objects, bucket_objects=bucket_objects, time_created=NOW)
    clients = {"default": fs, "customer": fs, "data_plane": fs}

    def _decrypt_preserving(data, uid):
        assert uid == UID
        if not data.startswith(b"ENC:"):
            raise ValueError("bad tag")
        return data[4:]

    with patch.object(dsar_export, "_storage_client", return_value=client), patch.object(
        dsar_export, "_credentials", return_value=FakeCredentials()
    ), patch.object(dsar_export, "_export_chunks", side_effect=_visible_export), patch.object(
        dsar_export, "_decrypt_audio", side_effect=_decrypt_preserving
    ), patch.object(
        dsar_export, "_now", return_value=NOW
    ), patch.object(
        dsar_export, "private_archive_bucket", return_value="omi-private-cloud-sync"
    ), patch.object(
        dsar_export, "_export_firestore_clients", return_value=clients
    ), patch.object(
        dsar_export_audio, "_derive_owner_key", return_value=aes_key
    ):
        dry = dsar_export.export(
            _args(include_staging_audio=True, include_speech_profile=True), _ctx(apply=False), ActionRecord("d1")
        )
        assert dry["staging_audio_deduped"] == 1
        assert dry["staging_audio_objects"] == 12  # all non-dup blobs pre-decrypt
        assert dry["session_staging_objects"] == 0
        assert dry["audio_omitted"] == 2
        assert dry["speech_profile_objects"] == 1
        assert dry["account_time_zone"] == "America/Los_Angeles"
        assert dry["held_deferred_deletes_count"] == 0

        rec = ActionRecord("a1")
        applied = dsar_export.export(
            _args(include_staging_audio=True, include_speech_profile=True), _ctx(apply=True), rec
        )

    assert applied["staging_audio_deduped"] == 1
    assert applied["staging_manifests_skipped"] == 2  # OMIRECORD1 + stage_record_plan
    assert applied["staging_audio_objects"] == 10  # 9 decrypted audio + 1 corrupt
    assert applied["session_staging_objects"] == 0
    assert applied["audio_omitted"] == 2
    assert applied["speech_profile_objects"] == 1
    assert applied["audio_undecryptable"] == 1  # only p_corrupt; p_plan was cleanly decrypted & skipped
    assert support_actions._content_free_summary(rec.summary) == rec.summary

    archive = zipfile.ZipFile(io.BytesIO(_uploaded(client).data))
    names = set(archive.namelist())
    # All sole-copy & counterexample segments included; only seg_dup, seg_manifest, seg_plan excluded.
    assert "audio/staging/seg_ready/aaaa1111aaaa1111aaaa1111aaaa1111.wav" in names
    assert "audio/staging/seg_unmatched/cccc3333cccc3333cccc3333cccc3333.wav" in names
    assert "audio/staging/seg_adjacent/dddd4444dddd4444dddd4444dddd4444.wav" in names
    assert "audio/staging/seg_gap/dddd5555dddd5555dddd5555dddd5555.wav" in names
    assert "audio/staging/seg_pending_proj/dddd6666dddd6666dddd6666dddd6666.wav" in names
    assert "audio/staging/seg_partial/dddd7777dddd7777dddd7777dddd7777.wav" in names
    assert "audio/staging/seg_promoted/dddd8888dddd8888dddd8888dddd8888.wav" in names
    assert "audio/staging/seg_art/eeee5555eeee5555eeee5555eeee5555.wav" in names
    assert "audio/staging/seg_coalesced/ffff8888ffff8888ffff8888ffff8888.wav" in names
    assert "audio/staging/seg_corrupt/00007777000077770000777700007777.enc" in names
    assert not any("seg_dup" in n for n in names)
    assert not any("seg_manifest" in n for n in names)
    assert not any("seg_plan" in n for n in names)
    assert not any("metadata.enc" in n for n in names)
    assert not any("session_staging" in name for name in names)
    assert "audio/speech_profile.wav" in names

    # Coalesced audio bytes extracted cleanly; internal arguments never leaked.
    assert archive.read("audio/staging/seg_coalesced/ffff8888ffff8888ffff8888ffff8888.wav") == wav_coalesced
    for member_name in names:
        assert b"MUST_NOT_LEAK" not in archive.read(member_name)
    assert archive.read("audio/staging/seg_promoted/dddd8888dddd8888dddd8888dddd8888.wav") == wav_promoted
    assert archive.read("audio/staging/seg_adjacent/dddd4444dddd4444dddd4444dddd4444.wav") == wav_adjacent
    assert archive.read("audio/staging/seg_gap/dddd5555dddd5555dddd5555dddd5555.wav") == wav_gap
    assert archive.read("audio/staging/seg_partial/dddd7777dddd7777dddd7777dddd7777.wav") == wav_partial_slice
    assert archive.read("audio/staging/seg_art/eeee5555eeee5555eeee5555eeee5555.wav") == wav_art

    assert archive.read("audio/speech_profile.wav") == wav_speech

    audio_manifest = json.loads(archive.read("audio/audio_manifest.json"))
    assert audio_manifest["account_time_zone"] == "America/Los_Angeles"
    by_path = {entry["archive_path"]: entry for entry in audio_manifest["entries"]}
    # P1-5: batch range filenames preserve exact milliseconds and handle integer ranges.
    assert (
        by_path["audio/chunks/conv1/1700000000.567-1700000060.000.batch.bin"]["captured_at_utc"]
        == "2023-11-14T22:13:20.567000Z"
    )
    assert by_path["audio/chunks/conv1/1700003595-1700003600.batch.bin"]["timestamp_source"] == "chunk_filename_epoch"
    assert not any("cap-held" in path for path in names)
    assert by_path["audio/playback/conv1/conversation.mp3"]["timestamp_source"] == "conversation_started_at"
    assert (
        by_path["audio/staging/seg_ready/aaaa1111aaaa1111aaaa1111aaaa1111.wav"]["timestamp_source"]
        == "batch_job_capture_at"
    )
    assert (
        by_path["audio/staging/seg_art/eeee5555eeee5555eeee5555eeee5555.wav"]["timestamp_source"]
        == "batch_artifact_capture_at"
    )

    assert by_path["audio/speech_profile.wav"]["category"] == "speech_profile"

    sha_map = {}
    for line in archive.read("MANIFEST.sha256").decode().splitlines():
        sha, name = line.split("  ", 1)
        sha_map[name] = sha
    assert set(sha_map) == names - {"MANIFEST.sha256"}
    for name, sha in sha_map.items():
        assert hashlib.sha256(archive.read(name)).hexdigest() == sha


def test_undecryptable_chunk_does_not_suppress_intact_staging_audio(monkeypatch):
    from utils.support import dsar_export_audio

    monkeypatch.setenv("REDIS_DB_HOST", dsar_export.PROD_REDIS_DB_HOST)
    monkeypatch.setenv("REDIS_DB_PORT", dsar_export.PROD_REDIS_DB_PORT)
    monkeypatch.setenv("REDIS_DB_PASSWORD", "synthetic-test-password")

    owner_key = hashlib.sha256(UID.encode()).hexdigest()
    aes_key = b"\x55" * 32
    ns = "batch_pipeline_prod"
    staging_bucket = "based-hardware-batch-pipeline-staging"
    p_seg = f"batch-pipeline/{ns}/owners/{owner_key}/audio/seg1/11111111111111111111111111111111.enc"
    wav_intact = b"RIFF\x24\x00\x00\x00WAVEfmt-intact"
    fs = _FakeFirestore(
        {
            f"{ns}_jobs/seg1": {
                "state": "committed",
                "capture_at": 1700000000.0,
                "duration_seconds": 60.0,
                "unit_kind": "conversation",
                "conversation_id": "conv1",
                "privacy_generation": 1,
            },
            f"{ns}_results/seg1": {"projection_state": "completed"},
        }
    )
    bucket_objects = {
        "omi-private-cloud-sync": {
            # Chunk fails decryption -> must NOT feed coverage index!
            f"chunks/{UID}/conv1/1700000000.000-1700000060.000.batch.enc": b"CORRUPTED_CIPHERTEXT",
        },
        "memories-recordings": {},
        staging_bucket: {
            p_seg: _seal_omibp1(
                aes_key,
                wav_intact,
                uid=UID,
                namespace=ns,
                segment_id="seg1",
                capture_at=1700000000.0,
                duration_seconds=60.0,
                conversation_id="conv1",
                privacy_generation=1,
            )
        },
    }
    client = FakeClient({}, bucket_objects=bucket_objects, time_created=NOW)
    clients = {"default": fs, "customer": fs, "data_plane": fs}
    with patch.object(dsar_export, "_storage_client", return_value=client), patch.object(
        dsar_export, "_credentials", return_value=FakeCredentials()
    ), patch.object(dsar_export, "_export_chunks", side_effect=_visible_export), patch.object(
        dsar_export, "_decrypt_audio", side_effect=_decrypt
    ), patch.object(
        dsar_export, "_now", return_value=NOW
    ), patch.object(
        dsar_export, "private_archive_bucket", return_value="omi-private-cloud-sync"
    ), patch.object(
        dsar_export, "_export_firestore_clients", return_value=clients
    ), patch.object(
        dsar_export_audio, "_derive_owner_key", return_value=aes_key
    ):
        applied = dsar_export.export(_args(include_staging_audio=True), _ctx(apply=True), ActionRecord("u1"))
    assert applied["staging_audio_deduped"] == 0
    assert applied["staging_audio_objects"] == 1
    archive = zipfile.ZipFile(io.BytesIO(_uploaded(client).data))
    assert archive.read("audio/staging/seg1/11111111111111111111111111111111.wav") == wav_intact


def test_fetch_account_metadata_skips_deleted_conversations_when_no_legal_hold_doc():
    from utils.support import dsar_export_audio, holds

    fs = _FakeFirestore({f"users/{UID}": {"time_zone": "UTC"}})
    with patch.object(holds, "held_deferred_deletes") as scan:
        meta = dsar_export_audio.fetch_account_metadata(fs, UID)
    scan.assert_not_called()
    assert meta == {"time_zone": "UTC", "data_protection_level": "enhanced", "held_deferred_deletes_count": 0}

    fs_held = _FakeFirestore(
        {
            f"users/{UID}": {"time_zone": "UTC"},
            f"legal_holds/{UID}": {"active": True},
            f"users/{UID}/deleted_conversations/c1": {"legal_hold_deferred": True, "erasure_armed": False},
        }
    )
    meta_held = dsar_export_audio.fetch_account_metadata(fs_held, UID)
    assert meta_held["held_deferred_deletes_count"] == 1


def test_readme_gates_legal_preservation_note_and_supports_readme_note(seams):
    from utils.support import dsar_export_audio

    note = "Operator scope clarification for this export."
    rec_none = ActionRecord("r0")
    with patch.object(
        dsar_export,
        "_account_metadata",
        return_value={"time_zone": "UTC", "data_protection_level": "enhanced", "held_deferred_deletes_count": 0},
    ):
        dsar_export.export(_args(readme_note=note), _ctx(apply=True), rec_none)
    readme_none = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data)).read("README.txt").decode()
    assert "legal preservation" not in readme_none
    assert "Notes:\n" + note in readme_none
    assert "Account time zone on file: UTC." in readme_none
    assert rec_none.summary["readme_note_provided"] is True
    assert note not in json.dumps(rec_none.summary)

    seams.created.clear()
    with patch.object(
        dsar_export,
        "_account_metadata",
        return_value={"time_zone": None, "data_protection_level": "enhanced", "held_deferred_deletes_count": 2},
    ):
        dsar_export.export(_args(), _ctx(apply=True), ActionRecord("r2"))
    readme_held = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data)).read("README.txt").decode()
    assert "Conversations you deleted that we are keeping under a legal preservation" in readme_held
    assert "excludes those conversations and their audio" in readme_held

    # P2-8: when audio=False and held_deferred_deletes > 0, do not claim audio is in audio/.
    seams.created.clear()
    with patch.object(
        dsar_export,
        "_account_metadata",
        return_value={"time_zone": None, "data_protection_level": "enhanced", "held_deferred_deletes_count": 2},
    ):
        dsar_export.export(_args(audio=False), _ctx(apply=True), ActionRecord("r3"))
    readme_no_audio = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data)).read("README.txt").decode()
    assert "Conversations you deleted that we are keeping under a legal preservation" in readme_no_audio
    assert "excludes those conversations and their audio" in readme_no_audio

    # P2-8: naive generated_at treated as UTC in serialize_audio_manifest.
    naive_manifest = json.loads(
        dsar_export_audio.serialize_audio_manifest(
            generated_at=datetime(2026, 11, 20, 12, 30, 0),
            account_time_zone=None,
            entries=[],
        )
    )
    assert naive_manifest["generated_at_utc"] == "2026-11-20T12:30:00Z"


def test_workdir_and_option_validation(seams, tmp_path):
    target_dir = tmp_path / "spool"
    target_dir.mkdir()
    result = dsar_export.export(_args(workdir=str(target_dir)), _ctx(apply=True), ActionRecord("w1"))
    assert result["zip_bytes"] > 0
    assert list(target_dir.iterdir()) == []

    with pytest.raises(dsar_export.DsarExportError, match="workdir"):
        dsar_export.export(_args(workdir=""), _ctx(apply=False), ActionRecord("w1b"))
    with pytest.raises(dsar_export.DsarExportError, match="workdir"):
        dsar_export.export(_args(workdir=str(tmp_path / "missing")), _ctx(apply=False), ActionRecord("w2"))
    with pytest.raises(dsar_export.DsarExportError, match="require --audio"):
        dsar_export.export(_args(audio=False, include_staging_audio=True), _ctx(apply=False), ActionRecord("w3"))
    with pytest.raises(dsar_export.DsarExportError, match="require --audio"):
        dsar_export.export(_args(audio=False, include_speech_profile=True), _ctx(apply=False), ActionRecord("w4"))
    with pytest.raises(dsar_export.DsarExportError, match="readme-note"):
        dsar_export.export(
            _args(readme_note="x" * (dsar_export.MAX_README_NOTE_CHARS + 1)), _ctx(apply=False), ActionRecord("w5")
        )


def test_cli_parses_new_optional_flags():
    default_args = _parser().parse_args(["dsar", "export", UID, "--approval", "n1"])
    assert default_args.include_staging_audio is False
    assert default_args.include_speech_profile is False
    assert default_args.readme_note is None
    assert default_args.workdir is None

    opt_args = _parser().parse_args(
        [
            "dsar",
            "export",
            UID,
            "--approval",
            "n1",
            "--include-staging-audio",
            "--include-speech-profile",
            "--readme-note",
            "custom note",
            "--workdir",
            "/tmp",
        ]
    )
    assert opt_args.include_staging_audio is True
    assert opt_args.include_speech_profile is True
    assert opt_args.readme_note == "custom note"
    assert opt_args.workdir == "/tmp"


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("in_json", [False, True])
def test_no_raw_audio_when_deletion_cannot_be_excluded(seams, apply, in_json):
    clients = _data_plane_clients()
    if in_json:
        dsar_export._export_chunks.side_effect = lambda uid, **kwargs: iter(
            ['{"recording_redactions":{"applied":true}}']
        )
    else:
        clients["data_plane"].collection.return_value.select.return_value.limit.return_value.stream.return_value = [
            object()
        ]
    with patch.object(dsar_export, "_export_firestore_clients", return_value=clients), patch.object(
        dsar_export, "_audio_blobs"
    ) as read:
        with pytest.raises(dsar_export.DsarExportError, match="no-audio"):
            dsar_export.export(_args(), _ctx(apply=apply), ActionRecord(action_id="partial"))
        read.assert_not_called()
    assert not seams.created


@pytest.mark.parametrize("deleted", [False, "row", "part"])
def test_copy_without_audio_says_why(seams, deleted):
    clients = _data_plane_clients()
    if deleted == "part":
        dsar_export._export_chunks.side_effect = lambda uid, **kwargs: iter(
            ['{"recording_redactions":{"applied":true}}']
        )
    clients["data_plane"].collection.return_value.select.return_value.limit.return_value.stream.return_value = (
        [object()] if deleted == "row" else []
    )
    with patch.object(dsar_export, "_export_firestore_clients", return_value=clients):
        dsar_export.export(_args(audio=False), _ctx(apply=True), ActionRecord(action_id="note"))
    readme = zipfile.ZipFile(io.BytesIO(_uploaded(seams).data)).read("README.txt").decode()
    assert "- Audio is not included in this copy." in readme
    assert "not requested" not in readme
    # A merge, a legal hold and a recording that is still being processed look the same here: the copy claims no deletion.
    reason = "Some conversations were deleted or merged, or are still being processed, and we cannot yet make sure"
    assert (reason in " ".join(readme.split())) is bool(deleted)
    assert "You deleted" not in readme


def test_deletion_after_audio_enumeration_stops_publication(seams):
    clients = _data_plane_clients()
    clients["data_plane"].collection.return_value.select.return_value.limit.return_value.stream.side_effect = [
        [],
        [object()],
    ]
    with patch.object(dsar_export, "_export_firestore_clients", return_value=clients):
        with pytest.raises(dsar_export.DsarExportError, match="no-audio"):
            dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="late"))
    assert not seams.created


def test_late_quarantine_stops_publication(seams):
    def changed(uid, *, audio, recheck=False):
        if recheck:
            audio.account({"uid": uid})
            return iter(())
        return _visible_export(uid, audio=audio)

    dsar_export._export_chunks.side_effect = changed
    with pytest.raises(dsar_export.DsarExportError, match="visibility changed"):
        dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id="late-quarantine"))
    assert not seams.created


def test_speech_profile_excludes_other_people_and_unverified_paths(seams):
    seams.objects.clear()
    seams.bucket_objects["speech-profiles"] = {
        f"{UID}/speech_profile.wav": b"control",
        f"{UID}/people_profiles/other/sample.wav": b"private",
        f"{UID}/other.wav": b"private",
    }
    result = dsar_export.export(_args(include_speech_profile=True), _ctx(apply=True), ActionRecord(action_id="profile"))
    assert result["speech_profile_objects"] == 1 and result["audio_omitted"] == 2
    assert result["audio_omitted_reasons"]["other_voice"] == result["audio_omitted_reasons"]["unrecognized"] == 1
    assert result["audio_review_required"] and result["signed_url"] is None
    with zipfile.ZipFile(io.BytesIO(_uploaded(seams).data)) as archive:
        assert archive.read("audio/speech_profile.wav") == b"control"
        assert b"Your voice profile is included in this archive." in archive.read("README.txt")
        assert not any("other" in path for path in archive.namelist())


@pytest.mark.parametrize("allowed", [True, False])
def test_profile_absence_requires_an_eligible_owner(seams, allowed):
    seams.objects.clear()
    seams.bucket_objects["speech-profiles"] = {} if allowed else {f"{UID}/speech_profile.wav": b"private"}

    def chunks(uid, *, audio, recheck=False):
        audio.account({"uid": uid, "private_cloud_sync_enabled": allowed})
        return iter(_export_text())

    dsar_export._export_chunks.side_effect = chunks
    dsar_export.export(_args(include_speech_profile=True), _ctx(apply=True), ActionRecord(action_id="profile"))
    with zipfile.ZipFile(io.BytesIO(_uploaded(seams).data)) as archive:
        readme = archive.read("README.txt").decode()
        assert ("Your voice profile was not found." in readme) == allowed
        assert ("Your voice profile is not included in this archive." in readme) != allowed
        assert "audio/speech_profile.wav" not in archive.namelist()


def test_session_audio_of_both_folders_is_selected_once_per_chunk():
    from utils.support import dsar_export_audio

    key, ns = b"\x42" * 32, "batch_pipeline_prod"
    owner = hashlib.sha256(UID.encode()).hexdigest()
    bucket = dsar_export_audio.staging_bucket_name()

    def path(folder, segment, namespace=ns, owner_key=owner, name="audio"):
        return f"batch-pipeline/{namespace}/{folder}/owners/{owner_key}/{segment}/{name}"

    def sealed(segment, body):
        return _seal_session_staging(key, body, segment_id=segment)

    staged, waiting, both = "a" * 64, "b" * 64, "c" * 64
    objects = {
        path("session-staging", staged): sealed(staged, b"staged"),
        path("session-waiting", waiting): sealed(waiting, b"waiting"),
        path("session-staging", both): sealed(both, b"both"),
        path("session-waiting", both): sealed(both, b"both"),
        # The same key in another namespace is another chunk.
        path("session-waiting", both, namespace="batch_pipeline_dev"): sealed(both, b"dev"),
        path("session-waiting", "d" * 64, name="result"): b"not audio",
        path("session-waiting", staged, owner_key="another-owner"): b"another owner",
    }
    client = FakeClient({}, bucket_objects={bucket: objects})
    selected = dsar_export_audio.select_staging_audio(client, None, UID, [])["session_staging_items"]

    with patch.object(dsar_export_audio, "_derive_owner_key", return_value=key):
        exported = {
            (item["namespace"], item["segment_id"]): dsar_export_audio.decrypt_session_staging_audio(
                item["blob"].download_as_bytes(), uid=UID, segment_id=item["segment_id"]
            )
            for item in selected
        }
    assert len(selected) == len(exported)
    assert exported == {
        (ns, staged): b"staged",
        (ns, waiting): b"waiting",
        (ns, both): b"both",
        ("batch_pipeline_dev", both): b"dev",
    }
    # The staged copy may go while the export runs, so the other one is read.
    assert {item["blob"].name for item in selected if item["segment_id"] == both and item["namespace"] == ns} == {
        path("session-waiting", both)
    }


@pytest.mark.parametrize("folder", ["session-staging", "session-waiting"])
def test_an_export_fails_when_a_session_audio_folder_cannot_be_listed(monkeypatch, folder):
    from utils.support import dsar_export_audio

    client = FakeClient({}, bucket_objects={dsar_export_audio.staging_bucket_name(): {}})
    listed = client.list_blobs

    def list_blobs(bucket, prefix):
        if f"/{folder}/" in prefix:
            raise PermissionError("403")
        return listed(bucket, prefix)

    monkeypatch.setattr(client, "list_blobs", list_blobs)
    with pytest.raises(PermissionError):
        dsar_export_audio.select_staging_audio(client, None, UID, [])


@pytest.mark.parametrize('apply', [False, True])
def test_staging_artifact_quarantine_checked_before_download(seams, monkeypatch, apply):
    from utils.support import dsar_export_audio

    bucket = dsar_export_audio.staging_bucket_name()
    ns = 'batch_pipeline_prod'
    owner = hashlib.sha256(UID.encode()).hexdigest()
    name = f'batch-pipeline/{ns}/owners/{owner}/audio/seg_art/eeee5555eeee5555eeee5555eeee5555.enc'
    aid = hashlib.sha256(f'seg_art\0gs://{bucket}/{name}'.encode()).hexdigest()
    fs = _FakeFirestore({f'{ns}_artifacts/{aid}': {'conversation_ids': ['conv1'], 'state': 'quarantined'}})
    seams.objects.clear()
    seams.bucket_objects[bucket] = {name: b'restricted'}
    monkeypatch.setattr(FakeBlob, 'download_as_bytes', lambda *_: pytest.fail('read quarantined staging artifact'))
    with patch.object(dsar_export, '_export_firestore_clients', return_value={'data_plane': fs}):
        result = dsar_export.export(
            _args(include_staging_audio=True), _ctx(apply=apply), ActionRecord(action_id='masked')
        )
    assert result['audio_omitted'] == 1
    assert result['staging_audio_objects'] == 0


def test_audio_exclusions_follow_linked_sources_once():
    audio = dsar_export.ExportAudio()
    audio.account({'uid': UID})
    rows = [
        {'id': 'erased', 'deleted_spans': [{'start': 1, 'end': 2}]},
        {'id': 'off', 'private_cloud_sync_enabled': False},
        {'id': 'early', 'pre_pairing_quarantined': True, 'v3_recording_ids': ['source']},
        {'id': 'source'},
        {'id': 'ok'},
    ]
    for row in rows:
        audio.links(row)
        audio.observe({**row, 'status': 'completed'}, whole=True)
    assert audio.allowed() == {'ok'}
    for cid in ['erased', 'off', 'source']:
        audio.omit(cid)
    assert audio.report()['audio_omitted_reasons'] == dict(
        deleted=1, prohibited=1, before_pairing=1, other_voice=0, unrecognized=0
    )
    assert audio.omitted == 3 and not audio.report()['audio_review_required']


@pytest.mark.parametrize('source, kept', [(None, True), ('ok', True), ('locked', False), ('unseen', False)])
@pytest.mark.parametrize(
    'link',
    [
        lambda cid: {'capture_source_conversation_id': cid},
        lambda cid: {'source_conversation_ids': cid and ['ok', cid]},
        lambda cid: {'projection_binding': cid and {'target_conversation_id': cid}},
        lambda cid: {'source_alias_fallback': cid and {'prior_dependencies': [cid]}},
    ],
)
def test_a_waiting_upload_follows_every_recording_it_may_come_from(link, source, kept):
    audio = dsar_export.ExportAudio()
    audio.account({'uid': UID})
    for row in [{'id': 'card'}, {'id': 'ok'}, {'id': 'locked', 'is_locked': True}]:
        audio.links(row)
        audio.observe({**row, 'status': 'completed'}, whole=True)
    job = {'state': 'result_ready', 'conversation_id': 'card', **link(source)}
    selection = {'staging_items': [{'job': job}]}
    dsar_export._filter_staging(selection, audio)
    assert len(selection['staging_items']) == int(kept)
    assert audio.omitted == (0 if kept else 1)
    ((field, value),) = link('ok').items()
    path = '.'.join([field, *value]) if isinstance(value, dict) else field
    assert path in dsar_export.dsar_export_audio._JOB_FIELD_PATHS


def test_a_waiting_upload_follows_the_recordings_its_stored_file_names():
    audio = dsar_export.ExportAudio()
    audio.account({'uid': UID})
    for row in [{'id': 'card'}, {'id': 'locked', 'is_locked': True}]:
        audio.links(row)
        audio.observe({**row, 'status': 'completed'}, whole=True)
    artifact = {'conversation_ids': ['card'], 'source_conversation_ids': ['locked']}
    selection = {'staging_items': [{'job': None, 'artifact': artifact}]}
    dsar_export._filter_staging(selection, audio)
    assert not selection['staging_items'] and audio.omitted == 1
    assert 'source_conversation_ids' in dsar_export.dsar_export_audio._ARTIFACT_FIELD_PATHS


@pytest.mark.parametrize(
    'field, value',
    [
        ('status', 'processing'),
        ('v3_pending', True),
        ('v3_backfill_deleted_copies', ['x']),
        ('merge_job_id', 'job'),
        ('sync_merged_into', 'other'),
        ('v3_claims_transferred_to', 'other'),
        ('send_blocked_spans', [{'start': 1, 'end': 2}]),
    ],
)
def test_each_state_withholds_the_audio(field, value):
    audio = dsar_export.ExportAudio()
    audio.account({'uid': UID})
    for row in [{'id': 'state', field: value}, {'id': 'plain'}]:
        audio.links(row)
        audio.observe({'status': 'completed', **row}, whole=True)
    assert audio.allowed() == {'plain'}


def test_unset_links_do_not_withhold_audio():
    audio = dsar_export.ExportAudio()
    audio.account({'uid': UID})
    model = {'v3_recording_ids': None, 'status': 'completed'}
    rows = [
        {**model, 'id': 'plain'},
        {**model, 'id': 'recording', 'claims': [{'conversation_id': 'card'}]},
        {**model, 'id': 'card', 'v3_recording_ids': ['recording']},
        {**model, 'id': 'cut', 'claims': [{'conversation_id': 'cut-card'}], 'deleted_spans': [{'start': 1, 'end': 2}]},
        {**model, 'id': 'cut-card', 'v3_recording_ids': ['cut']},
        {**model, 'id': 'broken', 'claims': 'text'},
        {**model, 'id': 'unknown', 'claims': None},
        {**model, 'id': 'empty-text', 'v3_recording_ids': ''},
        {**model, 'id': 'empty-map', 'v3_recording_ids': {}},
        {**model, 'id': 'broken-too', 'v3_recording_ids': {'0': 'plain'}},
        {**model, 'id': 'broken-link', 'claims': [None]},
    ]
    for row in rows:
        audio.links(row)
        audio.observe(row, whole=True)
    assert audio.allowed() == {'plain', 'recording', 'card'}


@pytest.mark.parametrize("apply", [False, True])
def test_incomplete_account_cannot_be_published(seams, monkeypatch, apply):
    old = dsar_export._spool_export

    def incomplete(uid, target):
        result = old(uid, target)
        result[0].audio.complete = False
        return result

    monkeypatch.setattr(dsar_export, '_spool_export', incomplete)
    monkeypatch.setattr(FakeBlob, 'generate_signed_url', lambda *a, **kw: pytest.fail('signed incomplete export'))
    monkeypatch.setattr(FakeBlob, 'upload_from_filename', lambda *a, **kw: pytest.fail('uploaded incomplete export'))
    with pytest.raises(dsar_export.DsarExportError, match='incomplete'):
        dsar_export.export(_args(audio=False), _ctx(apply=apply), ActionRecord(action_id='incomplete'))


def test_missing_owner_evidence_prevents_signing_profile(seams, monkeypatch):
    seams.objects.clear()
    seams.bucket_objects['speech-profiles'] = {f'{UID}/speech_profile.wav': b'control'}

    def unknown(uid, *, audio, recheck=False):
        audio.account({})
        return iter(_export_text())

    dsar_export._export_chunks.side_effect = unknown
    monkeypatch.setattr(FakeBlob, 'generate_signed_url', lambda *a, **kw: pytest.fail('signed unknown owner'))
    result = dsar_export.export(_args(include_speech_profile=True), _ctx(apply=True), ActionRecord(action_id='unknown'))
    assert result['audio_omitted_reasons']['unrecognized'] == result['audio_omitted'] == 1
    assert result['audio_review_required'] and result['signed_url'] is None


def test_incomplete_recheck_with_same_ids_prevents_publication(seams, monkeypatch):
    def incomplete(uid, *, audio, recheck=False):
        audio.complete = not recheck
        return _visible_export(uid, audio=audio)

    dsar_export._export_chunks.side_effect = incomplete
    monkeypatch.setattr(FakeBlob, 'generate_signed_url', lambda *a, **kw: pytest.fail('signed after incomplete check'))
    with pytest.raises(dsar_export.DsarExportError, match='visibility changed'):
        dsar_export.export(_args(), _ctx(apply=True), ActionRecord(action_id='incomplete-recheck'))
    assert not seams.created

"""Hermetic exercise of the separate DSAR job and ordinary visibility decisions."""

from datetime import datetime, timezone
import hashlib
import io
import json
from unittest.mock import Mock
import zipfile

import pytest

from scripts.support import dsar_job as job
from tests.unit.test_pre_pairing_quarantine_export import _doc, export_env
from tests.unit.test_support_dsar_export import FakeClient, _data_plane_clients
from utils.support import dsar_export as ds, dsar_parts as parts

NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)


class Sink(io.BytesIO):
    def __init__(self, blob):
        super().__init__()
        self.blob = blob

    def close(self):
        if not self.closed:
            self.blob.upload_from_string(self.getvalue(), if_generation_match=0)
        super().close()


class Blob:
    def __init__(self, name, store, source=b""):
        self.name = name
        self.store = store
        self.source = source
        self.generation = 123
        self.size = len(source)

    def download_to_file(self, writer, *, raw_download, if_generation_match):
        assert raw_download and if_generation_match == 123
        writer.write(self.store.get(self.name, self.source))

    def open(self, mode, **options):
        assert mode == "wb" and options["if_generation_match"] == 0
        assert options["chunk_size"] == 8 * 1024**2
        return Sink(self)

    def upload_from_string(self, value, *, if_generation_match, **kwargs):
        assert if_generation_match == 0
        if self.name in self.store:
            raise FileExistsError
        self.store[self.name] = value

    def reload(self):
        data = self.store[self.name]
        self.size = len(data)


class Storage(FakeClient):
    def __init__(self):
        super().__init__({f"playback/owner-synth/control/{i}.mp3": bytes([i]) * 2048 for i in range(3)})
        self.store = {}

    def bucket(self, name):
        if name == ds.EXPORT_BUCKET:
            return self
        return super().bucket(name)

    def blob(self, name):
        return Blob(name, self.store)

    def list_blobs(self, bucket, prefix):
        return [Blob(k, self.store, v) for k, v in self.objects.items() if k.startswith(prefix)]

    def completed(self):
        return [json.loads(data) for name, data in self.store.items() if name.endswith('/complete.json')]


@pytest.fixture
def setup(export_env, monkeypatch):
    rows = [_doc("control", started_at=NOW, quarantined=False)]
    export_env(NOW, {}, rows)
    approval = parts.Approval(
        ticket="test-ticket",
        uid="owner-synth",
        approval_id="id-1",
        approval_note_id="note-1",
        actor="qa",
        release="a" * 40,
        issued_at=int(NOW.timestamp()),
        expires_at=int(NOW.timestamp()) + 3600,
        audio=True,
        include_staging_audio=False,
        include_speech_profile=False,
    )
    client = Storage()
    db = _data_plane_clients()["data_plane"]
    monkeypatch.setenv("OMI_BACKEND_RELEASE_SHA", approval.release)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "test-execution")
    monkeypatch.setattr(ds, "_now", lambda: NOW)
    monkeypatch.setattr(ds, "_resolve_customer_data_plane", lambda: ({}, db))
    monkeypatch.setattr(ds, "_storage_client", lambda: client)
    monkeypatch.setattr(ds, "_account_metadata", lambda *_: {})
    return approval, client, db, rows


def test_independent_zip64_parts_and_replay(setup, monkeypatch):
    approval, client, db, _ = setup
    monkeypatch.setattr(parts, "_TARGET", 2000)
    result = ds.prepare_parts(approval)
    assert result["parts"] >= 2
    (receipt,) = client.completed()
    assert receipt["totals"] == result
    names = []
    for part in receipt["parts"]:
        data = client.store[part["name"]]
        assert len(data) == part["size"] and hashlib.sha256(data).hexdigest() == part["sha256"]
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            assert archive.testzip() is None
            assert "README.txt" in archive.namelist()
            members = archive.namelist()
            names.extend(members)
            manifest = archive.read("MANIFEST.sha256").decode().splitlines()
            assert len(manifest) == len(members) - 1
            for row in manifest:
                digest, name = row.split("  ", 1)
                assert hashlib.sha256(archive.read(name)).hexdigest() == digest
            audio = json.loads(archive.read("audio/audio_manifest.json"))
            assert {e["archive_path"] for e in audio["entries"]} == {n for n in members if n.endswith(".mp3")}
            for n in members:
                if n.endswith(".mp3") or n == "export.json":
                    assert archive.getinfo(n).extract_version >= 45
    assert names.count('export.json') == 1
    assert len([n for n in names if n.endswith(".mp3")]) == 3
    with pytest.raises(FileExistsError):
        ds.prepare_parts(approval)
    assert len(client.completed()) == 1


@pytest.mark.parametrize("case", ["expired", "future", "long", "release", "flags"])
def test_unapproved_never_starts(setup, case):
    a, client, db, _ = setup
    values = {
        "expired": dict(expires_at=a.issued_at),
        "future": dict(issued_at=a.issued_at + 1),
        "long": dict(expires_at=a.issued_at + 14401),
        "release": dict(release="b" * 40),
        "flags": dict(audio=False, include_staging_audio=True),
    }
    with pytest.raises(parts.PartError):
        ds.prepare_parts(a.model_copy(update=values[case]))
    assert not client.store
    db.collection.assert_not_called()


@pytest.mark.parametrize(
    "case",
    ["review", "scope", "size", "readback", "incomplete", "truncated", "lost", "audit", "expired", "sealed", "unknown"],
)
def test_no_publication_on_error(setup, monkeypatch, case):
    a, client, db, rows = setup
    if case in {"scope", "review"}:
        build = ds._build_zip

        def updated(*args, **kwargs):
            result = build(*args, **kwargs)
            result["_audio_scope"].complete = case != "scope"
            result["audio_review_required"] = case == "review"
            return result

        monkeypatch.setattr(ds, "_build_zip", updated)
    if case == "readback":
        original = Blob.reload

        def mutate(self):
            original(self)
            self.store[self.name] = b"X" * self.size

        monkeypatch.setattr(Blob, "reload", mutate)
    if case == "size":
        monkeypatch.setattr(Blob, "reload", lambda self: setattr(self, "size", -1))
    if case == "incomplete":
        monkeypatch.setattr(ds, "_export_chunks", lambda *args, **kw: iter(['{"export_complete":false}']))
    if case == "truncated":
        monkeypatch.setattr(Blob, "download_to_file", lambda self, w, **kw: w.write(b"x"))
    if case == "lost":
        original = Blob.reload

        def remove(self):
            original(self)
            rows[0]["deleted"] = True

        monkeypatch.setattr(Blob, "reload", remove)
    if case == "audit":
        db.collection.return_value.document.return_value.set.side_effect = [None, RuntimeError("audit")]
    if case == "expired":
        monkeypatch.setattr(parts.Approval, "check", Mock(side_effect=[None, parts.PartError("expired")]))
    if case == "sealed":
        client.objects["chunks/owner-synth/control/1.bin.enc"] = b"x"
        monkeypatch.setattr(parts, "_MAX_SEALED", 0)
    if case == "unknown":
        item = Blob("other", {}, b"")
        item.generation = None
        monkeypatch.setattr(Storage, "list_blobs", lambda *args, **kw: [item])
    with pytest.raises((RuntimeError, ds.DsarExportError, parts.PartError)):
        ds.prepare_parts(a)
    assert not client.completed()


@pytest.mark.parametrize("case", ["quarantined", "missing"])
def test_invisible_files_do_not_reach_any_part(setup, case):
    approval, client, _, rows = setup
    if case == "quarantined":
        rows[0]['pre_pairing_quarantined'] = True
    else:
        client.objects["playback/owner-synth/unknown/a.mp3"] = b"unknown"
    if case == "missing":
        with pytest.raises(parts.PartError, match="Review required"):
            ds.prepare_parts(approval)
        assert not client.completed()
    else:
        assert ds.prepare_parts(approval)["audio_omitted"] == 3
        assert client.completed()[0]["audio_omitted_reasons"]["before_pairing"] == 3
    archives = [data for name, data in client.store.items() if name.endswith(".zip")]
    assert archives
    for data in archives:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            assert not any("unknown" in n or case == "quarantined" and n.endswith(".mp3") for n in z.namelist())


def test_no_id_or_secret_on_failure(monkeypatch, capsys, tmp_path):
    secret = tmp_path / "approval"
    secret.write_text('{"ticket":"private-marker"}')
    monkeypatch.setattr(job, "_APPROVAL", secret)
    monkeypatch.setattr(job.sys, "argv", ["dsar_job"])
    for key, v in dict(EXECUTION="qa", TASK_INDEX="0", TASK_COUNT="1", TASK_ATTEMPT="0").items():
        monkeypatch.setenv("CLOUD_RUN_" + key, v)
    assert job.main() == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"status": "failed"} and not captured.err


@pytest.mark.parametrize("audio", [False, True])
@pytest.mark.parametrize("case", ["missing", "disappeared", "incomplete"])
def test_owner_and_final_pass_must_be_known(setup, monkeypatch, case, audio):
    approval, client, _, _ = setup
    approval = approval.model_copy(update={"audio": audio})
    original = ds._export_chunks

    def chunks(uid, *, audio, recheck=False, streaming=False):
        yield from original(uid, audio=audio, recheck=recheck, streaming=streaming)
        if (case == "missing" and not recheck) or (case == "disappeared" and recheck):
            audio.owner_known = False
        if case == "incomplete" and recheck:
            audio.complete = False

    monkeypatch.setattr(ds, "_export_chunks", chunks)
    with pytest.raises((parts.PartError, ds.DsarExportError)):
        ds.prepare_parts(approval)
    assert not client.completed()


@pytest.mark.parametrize("case", ["success", "override", "retry", "unrecognized"])
def test_job_uses_only_approved_options(setup, monkeypatch, tmp_path, capsys, case):
    approval, client, _, _ = setup
    secret = tmp_path / "approval"
    data = approval.model_dump()
    data["audio"] = False
    if case == "unrecognized":
        data["unknown"] = True
    secret.write_text(json.dumps(data))
    monkeypatch.setattr(job, "_APPROVAL", secret)
    monkeypatch.setattr(job.sys, "argv", ["job", "--audio"] if case == "override" else ["job"])
    monkeypatch.setenv("CLOUD_RUN_TASK_INDEX", "0")
    monkeypatch.setenv("CLOUD_RUN_TASK_COUNT", "1")
    monkeypatch.setenv("CLOUD_RUN_TASK_ATTEMPT", "1" if case == "retry" else "0")
    assert job.main() == (0 if case == "success" else 1)
    out = capsys.readouterr()
    assert not out.err and approval.uid not in out.out and approval.ticket not in out.out
    if case == "success":
        assert json.loads(out.out)["audio_objects"] == 0
        (receipt,) = client.completed()
        assert receipt["scope"] == ds.support_actions.digest(data)
        with zipfile.ZipFile(io.BytesIO(client.store[receipt["parts"][0]["name"]])) as z:
            assert not any(n.startswith("audio/") for n in z.namelist())
    else:
        assert not client.store


@pytest.mark.parametrize("case", ["oversized", "duplicate", "path", "upload", "inventory"])
def test_staging_limits_abort_before_completion(setup, monkeypatch, case):
    a, client, _, _ = setup
    if case == "oversized":
        monkeypatch.setattr(parts, "_LIMIT", parts._RESERVE + 1024)
    if case == "duplicate":
        client.objects["playback/owner-synth/control/NO.mp3"] = b"X"
        client.objects["playback/owner-synth/control/no.mp3"] = b"X"
    if case == "path":
        client.objects["playback/owner-synth/control/../escape.mp3"] = b"x"
    if case == "inventory":
        monkeypatch.setattr(parts, "_MAX_ITEMS", 2)
    if case == "upload":
        monkeypatch.setattr(parts, "_TARGET", 2000)
        original = Blob.open

        def fail(self, *args, **kw):
            if self.name.endswith("0002.zip"):
                raise RuntimeError("interrupted")
            return original(self, *args, **kw)

        monkeypatch.setattr(Blob, "open", fail)
    with pytest.raises(RuntimeError):
        ds.prepare_parts(a)
    assert not client.completed()
    if case == "upload":
        assert any(name.endswith("0001.zip") for name in client.store)

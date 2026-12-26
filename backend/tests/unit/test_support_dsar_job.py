"""Hermetic exercise of the separate DSAR job and ordinary visibility decisions."""

import base64
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import zipfile

import pytest

from scripts.support import dsar_job as job
from services.users import data_export
from tests.unit.test_pre_pairing_quarantine_export import _doc, export_env
from tests.unit.test_support_dsar_export import FakeClient, _data_plane_clients, _seal_omibp1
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
    def __init__(self, name, client, source=b""):
        self.name = name
        self.client = client
        self.store = client.store
        self.source = source
        self.generation = None if client.fault == "unknown" else 123
        self.size = parts._MAX_SEALED + 1 if client.fault == "sealed" and name.endswith(".enc") else len(source)

    def download_as_bytes(self, *, raw_download, if_generation_match):
        assert raw_download and if_generation_match == self.generation
        return self.source

    def download_to_file(self, writer, *, raw_download, if_generation_match):
        assert raw_download and if_generation_match == 123
        data = self.store.get(self.name, self.source)
        writer.write(data[:-1] if self.client.fault == "truncated" else data)

    def open(self, mode, **options):
        assert mode == "wb" and options["if_generation_match"] == 0
        assert options["chunk_size"] == 8 * 1024**2
        if self.client.fault == "upload" and self.name.endswith("0002.zip"):
            raise RuntimeError("interrupted")
        return Sink(self)

    def upload_from_string(self, value, *, if_generation_match, **kwargs):
        assert if_generation_match == 0
        if self.name.endswith(".json"):
            assert kwargs["retry"] is None
        if self.name in self.store:
            raise FileExistsError
        self.store[self.name] = value
        if self.name.endswith("/claim.json"):
            self.client.claim = self

    def reload(self):
        data = self.store[self.name]
        self.size = len(data)
        if self.client.fault == "readback":
            self.store[self.name] = b"X" * self.size
        if self.client.fault == "size":
            self.size -= 1
        if self.client.fault == "expired":
            self.client.now += timedelta(hours=2)
        if self.client.fault == "lost":
            self.client.rows[0]["deleted"] = True


class Storage(FakeClient):
    def __init__(self):
        super().__init__({f"playback/owner-synth/control/{i}.mp3": bytes([i]) * 2048 for i in range(3)})
        self.store = {}
        self.fault = None
        self.now = NOW

    def bucket(self, name):
        if name == ds.EXPORT_BUCKET:
            return self
        return super().bucket(name)

    def blob(self, name):
        return Blob(name, self)

    def get_blob(self, name):
        return self.claim if name in self.store else None

    def list_blobs(self, bucket=None, prefix="", *, versions=False, fields=None):
        if versions:
            assert bucket is None and fields == "items(name,generation),nextPageToken"
            return [Blob(k, self, v) for k, v in self.store.items() if k.startswith(prefix)]
        return [Blob(k, self, v) for k, v in self.objects.items() if k.startswith(prefix)]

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
    client.rows = rows
    db = _data_plane_clients()["data_plane"]
    monkeypatch.setenv("OMI_BACKEND_RELEASE_SHA", approval.release)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "test-execution")
    monkeypatch.setattr(ds, "_now", lambda: client.now)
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
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "second-execution")
    with pytest.raises(FileExistsError):
        ds.prepare_parts(approval)
    assert len(client.completed()) == 1
    assert not any(name.endswith('/failed.json') for name in client.store)


def test_every_readme_matches_the_exported_collections(setup, monkeypatch):
    approval, client, _, _ = setup
    monkeypatch.setattr(parts, "_TARGET", 200)
    labels = {
        "knowledge_nodes": "topics learned from your activity",
        "knowledge_edges": "connections between topics",
        "memory_graph_assertions": "relationships inferred from memories",
        "entity_pages": "summary pages about people and topics",
        "wrapped": "yearly recaps",
        "dream_vocabulary": "learned vocabulary",
        "folders": "conversation folders",
    }

    def rows(uid, name):
        if name in labels:
            yield {"id": f"synthetic-{name}"}

    monkeypatch.setattr(data_export, "_iter_user_subcollection", rows)
    ds.prepare_parts(approval)
    (receipt,) = client.completed()
    assert len(receipt["parts"]) > 1
    with zipfile.ZipFile(io.BytesIO(client.store[receipt["parts"][0]["name"]])) as first:
        payload = json.loads(first.read("export.json"))
    other = payload.get("other_data", {})
    # Text whose source conversations cannot be checked stays out, and every README names it.
    assert set(labels) & set(other) == {"folders", "dream_vocabulary", "memory_graph_assertions"}
    assert other.pop("memory_graph_assertions") == []  # this row names no memory in the file
    labels.pop("memory_graph_assertions")
    for part in receipt["parts"]:
        with zipfile.ZipFile(io.BytesIO(client.store[part["name"]])) as z:
            readme = z.read("README.txt").decode()
            assert (
                readme.count("If you need any of these categories, reply to your request and we will review it.") == 1
            )
            notes = readme.split("Not included:")[1].lower()
            assert "audio waiting for transcription" in notes and "verify every source" in notes
            assert "left out for now" in notes and "not been deleted from your account" in notes
            assert "desktop screen history" in notes and "original chat attachment files" in notes
            assert "original audio kept separately" in notes
            assert ("intermediate transcription results" in notes) == ("nested_records" not in payload)
            for key, label in labels.items():
                assert (label in notes) == (key not in other), key
                if key in other:
                    assert [row["id"] for row in other[key]] == [f"synthetic-{key}"]


def test_readme_handles_partial_collection_rollout_and_empty_arrays():
    counter = ds.SectionCounter()
    for char in '{"profile":{"wrapped":[]},"other_data":{"knowledge_nodes":[],"entity_pages":[{"id":"a"}]}}':
        counter.feed(char)
    notes = ds.dsar_coverage.exclusions(counter.counts, audio=True, staging=True).lower()
    assert "topics learned from your activity" not in notes and "summary pages about people" not in notes
    assert "connections between topics" in notes and "yearly recaps" in notes
    assert "original audio kept separately" not in notes


def test_portable_names_and_complete_private_checklist(setup, monkeypatch):
    approval, client, _, _ = setup
    filenames = ["CON.mp3", "東京/Привет.mp3", "A" * 290 + ".mp3", "é.mp3", "e\u0301.mp3", "file-000001.mp3"]
    objects = {f"audio/playback/control/{name}": f"sample {i}".encode() for i, name in enumerate(filenames)}
    client.objects = {
        name.replace("audio/playback/", "playback/owner-synth/"): value for name, value in objects.items()
    }
    monkeypatch.setattr(parts, "_TARGET", 200)
    ds.prepare_parts(approval)
    (receipt,) = client.completed()
    descriptor = receipt["checklist"]
    assert descriptor["name"].endswith("/private/id-1/PARTS.sha256")
    checklist = client.store[descriptor["name"]]
    assert descriptor["size"] == len(checklist)
    assert descriptor["sha256"] == hashlib.sha256(checklist).hexdigest()
    zips = receipt["parts"]
    assert len(zips) > 1
    expected = [f"# {len(zips)} ZIP files, {receipt['totals']['zip_bytes']} bytes total"]
    recovered = {}
    portable = set()
    for index, part in enumerate(zips, 1):
        name = f"part-{index:04d}.zip"
        assert part["name"].endswith("/" + name)
        data = client.store[part["name"]]
        expected.extend([f"# {name} {len(data)} bytes", f"{hashlib.sha256(data).hexdigest()}  {name}"])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            assert all(path.isascii() and len(path) < 50 for path in z.namelist())
            readme = z.read("README.txt").decode()
            assert "PARTS.sha256" in readme and "Get-FileHash" in readme and "shasum -a 256 -c" in readme
            for entry in json.loads(z.read("audio/audio_manifest.json"))["entries"]:
                path = entry["archive_path"]
                assert path.startswith("audio/playback/file-") and path.endswith(".mp3")
                assert path.casefold() not in portable
                portable.add(path.casefold())
                recovered[entry["original_archive_path"]] = z.read(path)
                assert hashlib.sha256(recovered[entry["original_archive_path"]]).hexdigest() == entry["sha256"]
    assert recovered == objects
    assert checklist.decode("ascii").splitlines() == expected
    assert all(name not in json.dumps(receipt, ensure_ascii=False) for name in objects)


@pytest.mark.parametrize("name", ["../x", "/x", "a//b", "a/./b", "a/../b", "a\\b", "C:x", "a\nb", "a\x00b"])
def test_portable_alias_does_not_bypass_original_name_checks(setup, name):
    approval, client, _, _ = setup
    client.objects[f"playback/owner-synth/control/{name}.mp3"] = b"sample"
    with pytest.raises(parts.PartError, match="Invalid"):
        ds.prepare_parts(approval)
    assert not client.completed()


@pytest.mark.parametrize("fault", ["write", "readback"])
def test_checklist_must_pass_readback_before_completion(setup, monkeypatch, fault):
    approval, client, _, _ = setup
    download = Blob.download_to_file

    upload = Blob.upload_from_string

    def write_index(self, data, **kwargs):
        if self.name.endswith("/PARTS.sha256") and fault == "write":
            raise RuntimeError("Simulated checklist write failure")
        upload(self, data, **kwargs)

    def corrupt_index(self, writer, **kwargs):
        if self.name.endswith("/PARTS.sha256"):
            writer.write(b"invalid")
        else:
            download(self, writer, **kwargs)

    monkeypatch.setattr(Blob, "upload_from_string", write_index)
    monkeypatch.setattr(Blob, "download_to_file", corrupt_index)
    with pytest.raises(RuntimeError, match="write failure|verification failed"):
        ds.prepare_parts(approval)
    assert not client.completed()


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
    client.fault = case
    if case == "incomplete":
        monkeypatch.setattr(ds, "_export_chunks", lambda *args, **kw: iter(['{"export_complete":false}']))
    if case == "audit":
        db.collection.return_value.document.return_value.set.side_effect = RuntimeError("audit")
    if case == "sealed":
        client.objects["chunks/owner-synth/control/1.bin.enc"] = b"x"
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


@pytest.mark.parametrize("case", ["success", "override", "retry", "unrecognized", "invalid"])
def test_job_uses_only_approved_options(setup, monkeypatch, tmp_path, capsys, case):
    approval, client, _, _ = setup
    secret = tmp_path / "approval"
    data = approval.model_dump()
    data["audio"] = False
    if case == "unrecognized":
        data["unknown"] = True
    if case == "invalid":
        data = {"ticket": approval.ticket}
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
        client.fault = case
    with pytest.raises(RuntimeError):
        ds.prepare_parts(a)
    assert not client.completed()
    if case == "upload":
        assert any(name.endswith("0001.zip") for name in client.store)


@pytest.mark.parametrize(
    "case", ["valid", "mixed", "invalid", "empty", "malformed", "wrong_hash", "record_manifest", "plan"]
)
def test_staging_wrapper_is_all_or_nothing(setup, monkeypatch, case):
    from utils.encryption import derive_key

    a, client, _, _ = setup
    a = a.model_copy(update={"include_staging_audio": True})
    valid = {
        "name": "test.bin",
        "body": base64.b64encode(b"recorded").decode(),
        "sha256": hashlib.sha256(b"recorded").hexdigest(),
    }
    invalid = {"name": "other.bin", "body": "!"}
    files = {
        "valid": [valid, {"body": "eHl6", "name": "test.opus"}],
        "mixed": [valid, invalid],
        "invalid": [invalid],
        "empty": [],
        "malformed": [None],
        "wrong_hash": [dict(valid, sha256="0" * 64)],
    }.get(case)
    payload = json.dumps({"files": files, "arguments": {"internal": "private-marker"}}).encode()
    if case == "record_manifest":
        payload = b'OMIRECORD1private-marker'
    if case == "plan":
        payload = b'{"fingerprint":"private-marker","units":[]}'
    ns = "batch_pipeline_prod"
    job_data = dict(conversation_id="control", capture_at=10, duration_seconds=12, privacy_generation=1)
    sealed = _seal_omibp1(derive_key(a.uid), payload, uid=a.uid, namespace=ns, segment_id="seg", **job_data)
    item = dict(
        blob=Blob("wrapper.enc", client, sealed),
        namespace=ns,
        segment_id="seg",
        filename="bundle.enc",
        job=job_data,
        artifact=None,
    )
    monkeypatch.setattr(ds, "_staging_audio_selection", lambda *args, **kw: {"staging_items": [item]})
    if case not in {"valid", "record_manifest", "plan"}:
        with pytest.raises(ds.DsarExportError, match="Incomplete staging audio"):
            ds.prepare_parts(a)
        assert not client.completed()
    else:
        ds.prepare_parts(a)
        assert len(client.completed()) == 1
    for name, data in client.store.items():
        if not name.endswith(".zip"):
            continue
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            assert all(b"private-marker" not in z.read(n) for n in z.namelist())
            staged = [z.read(n) for n in z.namelist() if n.startswith("audio/staging/")]
            assert staged == ([b"recorded", b"xyz"] if case == "valid" else [])


@pytest.mark.parametrize("audio,requested", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("present", [False, True])
@pytest.mark.parametrize("other", [False, True])
def test_profile_notices_match_each_zip_and_complete_receipt(setup, monkeypatch, audio, requested, present, other):
    approval, client, _, _ = setup
    approval = approval.model_copy(update={"audio": audio, "include_speech_profile": requested})
    monkeypatch.setattr(parts, "_TARGET", 200)
    profiles = []
    if present:
        profiles.append(Blob(f"{approval.uid}/speech_profile.wav", client, b"owner"))
    if other:
        profiles.append(Blob(f"{approval.uid}/people_profiles/other/sample.wav", client, b"other"))

    def discover(*args):
        assert requested
        return profiles

    monkeypatch.setattr(ds, "_speech_profile_blobs", discover)
    ds.prepare_parts(approval)
    (receipt,) = client.completed()
    included = "Your voice profile is included in this archive."
    excluded = "Your voice profile is not included in this archive."
    missing = "Your voice profile was not found."
    people = "Voice samples from other people's profiles are not included."
    expected = (included if present else missing) if requested else excluded
    assert receipt["speech_profile"] == expected and receipt["people_profiles"] == people
    assert not audio or len(receipt["parts"]) > 1
    found = 0
    for part in receipt["parts"]:
        with zipfile.ZipFile(io.BytesIO(client.store[part["name"]])) as archive:
            paths = [n for n in archive.namelist() if n.startswith("audio/speech_profile/")]
            assert all(archive.read(n) == b"owner" for n in paths)
            found += len(paths)
            notice = included if paths else (missing if expected == missing else excluded)
            for name in ("README.txt", "INDEX.html"):
                text = archive.read(name).decode()
                assert notice in text and people in text
                assert sum(text.count(s) for s in (included, excluded, missing)) == 1
                assert "people_profiles/" not in text
    assert found == int(requested and present)


@pytest.mark.parametrize("failure", ["list", "read"])
def test_profile_access_denied_never_completes(setup, monkeypatch, failure):
    approval, client, _, _ = setup
    approval = approval.model_copy(update={"include_speech_profile": True})

    def denied(*args, **kwargs):
        raise PermissionError

    blob = Blob(f"{approval.uid}/speech_profile.wav", client, b"owner")
    monkeypatch.setattr(blob, "download_to_file", denied)
    monkeypatch.setattr(ds, "_speech_profile_blobs", denied if failure == "list" else lambda *_: [blob])
    with pytest.raises(PermissionError):
        ds.prepare_parts(approval)
    assert not client.completed()


def test_html_index_uses_visible_titles_and_local_paths_only(setup, monkeypatch):
    approval, client, _, rows = setup
    title = "予定 <script>alert(1)</script> & звонок"
    rows[0]["structured"]["title"] = title
    hidden = _doc("hidden", started_at=NOW, quarantined=True)
    hidden["structured"]["title"] = "must not disclose"
    rows.append(hidden)
    client.objects = {
        "playback/owner-synth/control/私の<image>.mp3": b"123",
        "playback/owner-synth/control/пример.mp3": b"456",
    }
    monkeypatch.setattr(parts, "_TARGET", 200)
    ds.prepare_parts(approval)
    (receipt,) = client.completed()
    assert title not in json.dumps(receipt, ensure_ascii=False)
    for part in receipt["parts"]:
        with zipfile.ZipFile(io.BytesIO(client.store[part["name"]])) as z:
            listing = z.read("INDEX.html").decode()
            assert z.getinfo("INDEX.html").extract_version >= 45
            assert "INDEX.html" in z.read("README.txt").decode()
            assert "default-src 'none'" in listing
            assert "<script" not in listing and "<image>" not in listing and "must not disclose" not in listing
            entries = json.loads(z.read("audio/audio_manifest.json"))["entries"]
            assert listing.count("<tr>") == len(entries) + 1
            for entry in entries:
                assert f'href="{entry["archive_path"]}"' in listing
                assert "予定 &lt;script&gt;alert(1)&lt;/script&gt; &amp; звонок" in listing
                assert "2026-12-23" in listing
                assert ("私の&lt;image&gt;.mp3" if z.read(entry["archive_path"]) == b"123" else "пример.mp3") in listing


def test_index_multi_card_source_and_missing_dates(setup):
    _, client, _, _ = setup
    view = ds.ExportAudio()
    view.account({"private_cloud_sync_enabled": True})
    view.labels = {}
    for key in ("a", "b"):
        row = _doc(key, started_at=NOW, quarantined=False)
        row["v3_recording_ids"] = ["source"]
        row["structured"]["title"] = "Meeting " + key
        view.links(row)
        view.observe(row, whole=True)
    view.observe(_doc("source", started_at=NOW, quarantined=False, recording=True), whole=True)
    export = parts.ZipParts(client, "qa")
    export.cards = view.index_cards()
    entry = dict(
        archive_path="audio/chunks/file-000001.bin",
        original_archive_path="audio/chunks/x.bin",
        category="chunk",
        conversation_id="source",
        captured_at_utc=None,
    )
    listing = export._index_row(entry)
    assert "Meeting a" in listing and "Meeting b" in listing and "Unknown" in listing
    assert listing.count("2026-12-23T00:00:00Z") == 2
    view.block("a", "deleted")
    assert not view.index_cards()
    profile = export._index_row(dict(entry, conversation_id=None, category="speech_profile"))
    assert "Voice profile" in profile and "Meeting" not in profile
    export.staging_cards[entry["original_archive_path"]] = ["source", "b"]
    staging = export._index_row(dict(entry, category="session_staging", conversation_id=None))
    assert staging.count("Meeting a") == staging.count("Meeting b") == 1
    export.staging_cards.clear()
    export.cards["source"]["b"] = export.cards["source"]["a"]
    duplicate = export._index_row(entry)
    assert duplicate.count("Meeting a") == 2 and "<bdi>a</bdi>" in duplicate and "<bdi>b</bdi>" in duplicate


def test_index_bytes_rotate_parts_before_the_hard_limit(setup, monkeypatch):
    approval, client, _, rows = setup
    # Each escaped title costs 5,600 UTF-8 bytes. The first part also holds export.json.
    rows[0]["structured"]["title"] = "&ю" * 800
    client.objects = {f"playback/owner-synth/control/{i}.mp3": bytes([i]) * 2048 for i in range(5)}
    monkeypatch.setattr(parts, "_RESERVE", 12_000)
    monkeypatch.setattr(parts, "_LIMIT", 34_400)
    totals = ds.prepare_parts(approval)
    (receipt,) = client.completed()
    assert totals == receipt["totals"]
    counts = []
    recovered = []
    for part in receipt["parts"]:
        data = client.store[part["name"]]
        assert len(data) == part["size"] <= parts._LIMIT
        assert hashlib.sha256(data).hexdigest() == part["sha256"]
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            assert archive.testzip() is None
            index = archive.read("INDEX.html").decode()
            entries = json.loads(archive.read("audio/audio_manifest.json"))["entries"]
            counts.append(len(entries))
            assert index.count("&amp;ю" * 800) == len(entries)
            for entry in entries:
                assert index.count(f'href="{entry["archive_path"]}"') == 1
                recovered.append(archive.read(entry["archive_path"]))
    assert counts == [1, 2, 2]
    assert recovered == list(client.objects.values())


def test_index_too_large_for_fresh_part_never_completes(setup, monkeypatch):
    approval, client, _, rows = setup
    rows[0]["structured"]["title"] = "&ю" * 800
    client.objects = {"playback/owner-synth/control/0.mp3": b"a" * 2048}
    monkeypatch.setattr(parts, "_RESERVE", 12_000)
    monkeypatch.setattr(parts, "_LIMIT", 19_000)
    with pytest.raises(parts.PartError, match="index exceed"):
        ds.prepare_parts(approval)
    assert not client.completed()
    assert not any(name.endswith("PARTS.sha256") for name in client.store)

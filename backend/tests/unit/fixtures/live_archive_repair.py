"""In-memory recording, conversation and job for the live-archive repair tests."""

import hashlib
import json
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from database import audio_timeline
from scripts import repair_live_archive as tool

START = datetime.now(timezone.utc) - timedelta(days=6)
USER = 'users/secret'
ROW = USER + '/conversations/rec'
CARD = USER + '/conversations/card'
JOB = tool.JOBS + '/job'
COMMON = dict(
    data_protection_level='standard',
    private_cloud_sync_enabled=True,
    status='completed',
    started_at=START,
    finished_at=START + timedelta(seconds=20),
)
SPEECH = (
    'We decided to meet at the station tomorrow morning to discuss the new budget and finalize our plans for next week.'
)


def word(text=SPEECH, start=1, end=8):
    return dict(text=text, start=start, end=end, speaker='SPEAKER_00', is_user=False)


def heard(segments):
    """Stored lines as the recognizer returned them: without the id and voice the repair gives its new ones."""
    own = ('id', 'speaker_id', 'speaker_id_scope')
    return [
        (
            {**{k: v for k, v in s.items() if k not in own}, 'speaker': 'SPEAKER_00'}
            if 'live-archive-repair:' in s.get('speaker_id_scope', '')
            else s
        )
        for s in segments
    ]


def blob(start, end, sync=False):
    return Obj(
        name=f'chunks/secret/rec/{start}.batch.bin',
        generation=123,
        metadata=dict(
            v2_start=START.timestamp() + start,
            v2_samples=(end - start) * 16000,
            v2_sample_rate=16000,
            **({'rendition': 'sync-pcm-reencode'} if sync else {}),
        ),
    )


PICK = START.strftime('%Y-%m-%dT%H:%MZ:') + hashlib.sha256(b'job').hexdigest()[:16]
LEDGER = ROW + '/pipeline_ledger/live_archive_repair'


class Ref:
    def where(self, filter):
        docs = getattr(self, 'docs', [Ref(self.db, k).get() for k in self.db.rows if k.startswith(tool.JOBS + '/')])
        self.docs = [
            d
            for d in docs
            if (value := d.to_dict().get(filter.field_path)) and (value >= filter.value) == (filter.op_string == '>=')
        ]
        return self

    def stream(self, **kwargs):
        return iter(self.docs)

    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path.split('/')[-1]

    def collection(self, k):
        return Ref(self.db, self.path + '/' + k)

    document = collection

    def get(self, transaction=None, **kwargs):
        if transaction:
            assert not transaction.write_results
        data = deepcopy(self.db.rows.get(self.path))
        return Obj(
            reference=self,
            id=self.id,
            exists=data is not None,
            to_dict=lambda: deepcopy(data),
            update_time=self.db.times.get(self.path, START),
        )


class DB:
    def __init__(self):
        self.times = {}
        self.rows = {
            USER: dict(private_cloud_sync_enabled=True, data_protection_level='standard'),
            JOB: dict(
                terminal_at=START,
                uid='secret',
                conversation_id='rec',
                status='dead_letter',
                requires_byok=False,
                finalization_revision=1,
            ),
            ROW: dict(
                **COMMON,
                record_lane_owner='batch_live_v1',
                finalization_job_id='job',
                finalization_revision=1,
                finalization_status='dead_letter',
                server_batch_audio_received=True,
                transcript_segments=[],
            ),
        }

    def collection(self, k):
        return Ref(self, k)

    def transaction(self, max_attempts):
        now = datetime.now(timezone.utc)

        def write(ref, data):
            self.rows[ref.path] = deepcopy(data)
            self.times[ref.path] = now
            tx.write_results.append(Obj(update_time=self.times[ref.path]))

        def delete(ref):
            self.rows.pop(ref.path)
            tx.write_results.append(Obj(update_time=now))

        tx = Obj(set=write, delete=delete, write_results=[])
        return tx


@pytest.fixture
def setup(monkeypatch):
    preflight, enqueue = Mock(), Mock(return_value=True)
    monkeypatch.setattr(tool.quiet, 'check_summary_queues', preflight)
    monkeypatch.setattr(tool.quiet.triggers, 'enqueue_summary', enqueue)
    db = DB()
    db.rows[ROW]['claims'] = [dict(conversation_id='card', start=START, end=COMMON['finished_at'])]
    db.rows[CARD] = failed_card('card')
    monkeypatch.setattr(tool.core.firestore, 'transactional', lambda f: f)
    monkeypatch.setattr(tool, 'prepare', lambda *a: None)

    def recognize(*args):
        assert db.rows[ROW][tool.MARK]['state'] == 'claimed'
        return [word()]

    paid = Mock(side_effect=recognize)
    real_recognize = tool.recognize
    monkeypatch.setattr(tool, 'recognize', paid)
    bucket = Obj(list_blobs=lambda **kw: [blob(0, 20)])
    storage = Obj(bucket=lambda name: bucket)
    mod = Obj(timeline=audio_timeline)

    def item():
        return tool.Recording(db, 'job', Counter(), Counter())

    yield Obj(
        db=db,
        preflight=preflight,
        enqueue=enqueue,
        mod=mod,
        storage=storage,
        paid=paid,
        real_recognize=real_recognize,
        item=item,
        run=lambda apply=True: item().repair(mod, storage, apply),
        bucket=bucket,
    )


@pytest.fixture
def cli(setup, monkeypatch, capsys):
    monkeypatch.setenv('CLOUD_RUN_JOB', 'backend-sync-live-archive')
    monkeypatch.setenv('MODULATE_API_KEY', 'dummy')
    monkeypatch.setattr(tool.core.firestore, 'Client', lambda **kw: setup.db)
    monkeypatch.setattr(tool.core.storage, 'Client', lambda **kw: setup.storage)
    monkeypatch.setattr(tool.core, 'runtime', lambda: setup.mod)

    def invoke(action, *args, code=0, pick=PICK):
        result = tool.main([action, '--pick', pick, *args])
        captured = capsys.readouterr()
        assert not captured.err and len(captured.out.splitlines()) == 1
        assert all(value not in captured.out for value in ('secret', SPEECH, PICK, '"rec"', '"job"'))
        assert result == code, captured.out
        return json.loads(captured.out)

    return invoke


def failed_card(cid, start=START, shared=False):
    return dict(
        COMMON,
        id=cid,
        created_at=start,
        started_at=start,
        finished_at=start + timedelta(seconds=20),
        v3_derived=True,
        v3_recording_ids=['rec', 'other'] if shared else ['rec'],
        v3_process_failed=True,
        v3_process_failure_reason='transcription',
        sync_content_revision=1,
        structured={'title': 'Station budget'},
        language='en',
        transcript_segments=[word(SPEECH * 6, 8, 20)],
    )


def fail_commit(monkeypatch, at, after=False):
    """Crash the repair right before (or right after) one of its commits."""
    commit = tool.Recording.commit

    def crash(self, step, patches):
        if after or step != at:
            commit(self, step, patches)
        if step == at:
            raise OSError()

    monkeypatch.setattr(tool.Recording, 'commit', crash)

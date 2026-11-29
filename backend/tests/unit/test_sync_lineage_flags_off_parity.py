"""Dedupe/coverage OFF retain baseline behavior plus mandatory safety stamps.

The frozen source fixture includes the explicit, unconditional sync-intake keep
record from #23370. It is literal expected data, independent of the production
stamp helper, so payload bytes (including the decision) still compare exactly.
"""

import hashlib
import json
import logging
import sys
import threading
import types
from copy import deepcopy
from datetime import datetime
from enum import Enum
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.unit import test_sync_lineage_dedupe_replay as helpers
from tests.unit.test_sync_lineage_overlap import overlap_rows, straddling_rows
from tests.unit.test_sync_recording_lineage import ORIGIN, spans, sync_chunk
from utils.sync import assignment, recording_lineage

BASE = '35238e1dbeb6bb59821e5d01e281eb26d7dfbf0d'
SNAPSHOT = Path(__file__).parent / 'fixtures' / 'sync_lineage_main_parity.json'
FLAGS = (
    'SYNC_LINEAGE_LIVE_DEDUPE_ENABLED',
    'SYNC_WAL_AUDIO_COVERAGE_ENABLED',
)


def _source(path):
    snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    assert snapshot['revision'] == BASE
    source = snapshot['sources'][path]
    assert hashlib.sha256(source.encode()).hexdigest() == snapshot['sha256'][path]
    return source


def _load(name, source, monkeypatch, namespace=None):
    module = types.ModuleType(name)
    if namespace is not None:
        module.__dict__.update(namespace)
    monkeypatch.setitem(sys.modules, name, module)
    # The lineage baseline predates graduation. Pin its removed recovery
    # switch to the shipped ON behavior without restoring a production API.
    source = source.replace('from config.sync_assignment_recovery import sync_assignment_recovery_enabled\n', '')
    # Adapt only the import path after verifying the frozen source hash.
    source = source.replace('from utils.conversation_continuity import', 'from models.conversation_continuity import')
    module.sync_assignment_recovery_enabled = lambda: True
    module.capture_evidence_dark_write_enabled = lambda: True
    # Historical snapshot only: the retired Episodes intake attach (SCA-5535) wrote no lineage state.
    source = source.replace('            attach_episode=schedule_synced_intake_attach,\n', '')
    # Historical snapshot only: its retired timer is not a production seam.
    module.schedule_syncing_temporal_file_deletion = lambda _path: None
    exec(compile(source, name, 'exec', flags=0x1000000), module.__dict__)
    return module


def _normalize(value):
    if isinstance(value, datetime):
        return {'datetime': value.isoformat()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        # Phase A globally adds timing metadata even while lineage features are off.
        # Its values and placement are asserted by test_recorded_span; compare the
        # retained lineage payload here against the immutable pre-span snapshot.
        from utils.conversations.recorded_time import SPAN_FIELDS

        return {str(key): _normalize(item) for key, item in value.items() if key not in SPAN_FIELDS}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_normalize(item) for item in value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError(type(value).__name__)


def _bytes(value):
    return json.dumps(_normalize(value), sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _rows(store):
    return [{'path': list(key), 'row': value} for key, value in sorted(store.rows.items())]


def _intake(module, store, incoming, *, candidate_id=None, target_id=None):
    result = module.assign_in_transaction(
        store.transaction(),
        store.collection('users').document('u'),
        incoming,
        candidate_id=candidate_id,
        target_id=target_id,
        decode=deepcopy,
        encode=deepcopy,
        invalidate=lambda payload: None,
    )
    # Match lifecycle intake: consume the transient observation before the
    # returned conversation reaches enrichment or behavioral parity checks.
    result[0].pop('_sync_projected_size_bucket', None)
    result[0].pop('_sync_published_observations', None)
    return result


def _drive(module, patch, store, texts, assignment_module, capture_enabled):
    from models.transcript_segment import TranscriptSegment
    from utils.conversations import lifecycle

    patch.setattr(module, 'get_syncing_file_temporal_signed_url', lambda _path: 'file://x')
    patch.setattr(module, 'get_prerecorded_service', lambda _lang: ('deepgram', 'cfg', 'nova-3'))
    patch.setattr(module, 'prerecorded', lambda *args, **kwargs: (['w'], 'en'))
    patch.setattr(
        module,
        'postprocess_words',
        lambda *args, **kwargs: [
            TranscriptSegment(
                id=f'stable-{i}',
                text=text,
                start=i * 10.0 + 0.7,
                end=i * 10.0 + 10.7,
                speaker='SPEAKER_00',
                is_user=False,
                speaker_id=0,
            )
            for i, text in enumerate(texts)
        ],
    )
    patch.setattr(module, 'get_timestamp_from_path', lambda _path: helpers.T0 + 40)
    patch.setattr(module, 'identify_speakers_for_segments', lambda *args, **kwargs: None)
    patch.setattr(module.conversations_db, 'get_manual_speaker_receipt', lambda *args: {})
    patch.setattr(
        lifecycle,
        'ingest_sync_conversation',
        lambda uid, incoming, **kwargs: _intake(assignment_module, store, incoming, **kwargs),
    )
    finish = MagicMock()
    patch.setattr(module, 'finish_sync_segment', finish)
    response = {'new_memories': set(), 'updated_memories': set()}
    mapping = {
        'claim': {
            'capture_root': '00000000-0000-4000-8000-000000000001',
            'clock_epoch': 0,
            'rate_hz': 16000,
            'channel': 'mono',
            'codec': 'pcm16',
            'source_frame_start': 0,
            'frame_count': len(texts) + 2,
        },
        'offsets': [i * 160000 for i in range(len(texts) + 3)],
        'incomplete': False,
    }
    ok = module.process_segment(
        '/tmp/wal.wav',
        'u',
        response,
        threading.Lock(),
        [],
        target_conversation_id=helpers.LIVE_ID,
        client_device_id='pendant',
        lineage_binding='stamp_fallback',
        source_position_map=(mapping, 0) if capture_enabled else None,
    )
    return ok, response, finish


@pytest.fixture(autouse=True, params=['off', 'disabled-typo'])
def off(monkeypatch, request):
    # This immutable pre-hold snapshot specifies the rollback/eager behavior.
    monkeypatch.setenv('SYNC_PROCESSING_HOLD_ENABLED', 'false')
    monkeypatch.setenv('LATE_AUDIO_SYNC_INTAKE_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATION_OCCASION_RELEVANCE_ENABLED', 'false')
    for flag in FLAGS:
        monkeypatch.setenv(flag, request.param)

    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_ENABLED', 'true')
    # The fresh conversation turn is a throughput guard outside lineage parity; this
    # hermetic run has no Redis, so leaving it on would add its 'unavailable' log line.
    monkeypatch.setenv('SYNC_FRESH_CONVERSATION_TURN', 'off')
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', '')  # Explicit legacy global policy.


@pytest.fixture
def frozen(monkeypatch):
    from utils.sync import legacy_segment_core as pipeline

    assert callable(pipeline.process_segment)
    return (
        _load('frozen_main_assignment', _source('backend/utils/sync/assignment.py'), monkeypatch),
        _load('frozen_main_lineage', _source('backend/utils/sync/recording_lineage.py'), monkeypatch),
    )


@pytest.mark.parametrize('kind', ['mixed40', 'mixed1200', 'all_repeat', 'same_range', 'new_row', 'pinned'])
def test_assignment_matches_frozen_main_or_unstamped_gap_routing(frozen, kind):
    old, _ = frozen
    row = helpers.live_row()
    if kind == 'pinned':
        row['audio_timeline'] = {'version': 2}
    texts = [helpers.reworded(text) for text in helpers.LIVE]
    if kind in ('mixed40', 'mixed1200', 'new_row', 'pinned'):
        texts += helpers.NEW
    incoming = helpers.wal(1200 if kind == 'mixed1200' else 40, texts)
    if kind == 'same_range':
        incoming = helpers.wal_at(helpers.T0, [helpers.LIVE[0]], 10.0)
    if kind == 'pinned':
        incoming = helpers.wal(-40, helpers.NEW)
    incoming['_sync_lineage_binding'] = 'stamp_fallback'
    helpers.prove(incoming, row)
    outputs = []
    for module in (old, assignment):
        store = helpers.seeded_store([] if kind == 'new_row' else [row])
        candidate = deepcopy(incoming)
        if module is old:
            candidate.pop('_sync_lineage_binding')
        # The stamp-gap guard is deliberately independent of these two switches.
        # Preserve the long-gap case: its new result must equal frozen main's
        # ordinary unstamped routing, with the live row completely unchanged.
        target = None if kind == 'new_row' or (module is old and kind == 'mixed1200') else row['id']
        result = _intake(module, store, candidate, target_id=target)
        if kind == 'mixed1200':
            assert store.rows[('users', 'u', 'conversations', row['id'])] == row
            if module is assignment:
                assert result[0].pop('_sync_lineage_stamp_gap_refused') is True
        outputs.append(_bytes({'result': result, 'rows': _rows(store)}))
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize('stamp', [None, 'GEN-A', 'GEN-B', 'UNRELATED'])
@pytest.mark.parametrize('kind', ['strict', 'tolerant'])
def test_overlap_targets_counts_and_log_bytes_match_main(frozen, stamp, caplog, kind):
    _, old = frozen
    rows, span = (overlap_rows(), (44300, 44330)) if kind == 'strict' else (straddling_rows(), (44399, 44410))
    chunk = sync_chunk(span[0], span[1], 'synthetic buffered speech before creation')
    output, messages = [], []
    for module in (old, recording_lineage):
        plan = module.select_segment_targets(
            rows,
            ORIGIN,
            spans([chunk]),
            stamped_target=stamp,
            source='omi',
            client_device_id='pendant',
            is_locked=False,
        )
        output.append(
            _bytes(
                {
                    key: getattr(plan, key)
                    for key in ('targets', 'outcome', 'reason', 'counts', 'generations', 'rows', 'degraded')
                }
            )
        )
        caplog.clear()
        with caplog.at_level(logging.INFO):
            module._emit(plan, 'synthetic-job')
        messages.append(_bytes([record.getMessage() for record in caplog.records]))
    assert output[0] == output[1]
    assert messages[0] == messages[1]


@pytest.mark.parametrize('rows', [[], overlap_rows()])
def test_resolver_read_calls_results_and_logs_match_main(frozen, monkeypatch, caplog, rows):
    from database import sync_recording_lineage as db

    _, old = frozen
    result = []
    for module in (old, recording_lineage):
        with monkeypatch.context() as patch:
            query = MagicMock(return_value=deepcopy(rows))
            origin = MagicMock(return_value=[])
            probe = MagicMock(return_value=None)
            patch.setattr(db, 'get_recording_generations', query)
            patch.setattr(db, 'get_origin_generation', origin)
            patch.setattr(db, 'get_recording_id_probe', probe)
            caplog.clear()
            with caplog.at_level(logging.INFO):
                targets = module.resolve_segment_targets(
                    'u',
                    ORIGIN,
                    {'s': (44300, 44330)},
                    stamped_target=None,
                    source='omi',
                    client_device_id='pendant',
                    is_locked=False,
                    job_id='synthetic-job',
                )
            probe.assert_not_called()
            calls = [
                [{'args': call.args, 'kwargs': call.kwargs} for call in mock.call_args_list] for mock in (query, origin)
            ]
            result.append(
                _bytes({'targets': targets, 'calls': calls, 'logs': [r.getMessage() for r in caplog.records]})
            )
    assert result[0] == result[1]


@pytest.mark.parametrize('capture_enabled', [True])
@pytest.mark.parametrize('texts', [helpers.NEW, [helpers.reworded(text) for text in helpers.LIVE]])
def test_process_segment_saved_rows_results_finish_and_log_bytes_match_main(
    frozen, monkeypatch, caplog, texts, capture_enabled
):

    from utils import capture_evidence, metrics
    from utils.sync import legacy_segment_core as pipeline

    old_assignment, _ = frozen
    # The frozen source predates the minimal-redrive deletion (plan C C11); its
    # default (non-minimal) path is a passthrough, which the shim reproduces.
    minimal_redrive = types.SimpleNamespace(
        MINIMAL='minimal',
        ProviderUnavailable=type('ProviderUnavailable', (Exception,), {}),
        select_service=lambda _mode, language, _dispatch, select: select(language),
        segment_target=lambda _mode, target, *_args: target,
    )
    module = _load(
        'frozen_main_process',
        _source('process_segment'),
        monkeypatch,
        {**pipeline.__dict__, 'minimal_redrive': minimal_redrive},
    )
    for name in ('bounded_envelope', 'merge_track_receipts', 'sync_segment_receipt', 'unknown_envelope'):
        module.__dict__[name] = getattr(capture_evidence, name)
    module.OMI_CAPTURE_EVIDENCE_ENVELOPES_TOTAL = metrics.OMI_CAPTURE_EVIDENCE_ENVELOPES_TOTAL
    # The frozen source predates graduation of this switch. Its shipped ON
    # value is already pinned in _load; the production config API is retired.
    original = module.process_segment

    def old_process(*args, lineage_binding=None, **kwargs):
        assert lineage_binding == 'stamp_fallback'
        return original(*args, **kwargs)

    module.process_segment = old_process
    outputs = []
    for process_module, assignment_module in ((module, old_assignment), (pipeline, assignment)):
        store = helpers.seeded_store([helpers.live_row()])
        with monkeypatch.context() as patch:
            caplog.clear()
            with caplog.at_level(logging.INFO):
                ok, response, finish = _drive(process_module, patch, store, texts, assignment_module, capture_enabled)
            calls = [
                {'args': [call.args[0], call.args[1], call.args[2], call.args[4]], 'kwargs': call.kwargs}
                for call in finish.call_args_list
            ]
            outputs.append(
                _bytes(
                    {
                        'ok': ok,
                        'response': response,
                        'rows': _rows(store),
                        'finish': calls,
                        # Shadow comparison telemetry is new; serving events,
                        # persisted rows and results must retain their old bytes.
                        # The episodes intake attach (with its capability-marker
                        # read) is likewise new additive telemetry, not a sync
                        # serving change.
                        'logs': [
                            record.getMessage()
                            for record in caplog.records
                            if not record.getMessage().startswith(
                                (
                                    'event=refactor_shadow ',
                                    'event=episodes_client_seen_',
                                    'event=episode_sync_intake_attach',
                                )
                            )
                        ],
                    }
                )
            )
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize('capture_enabled', [True])
@pytest.mark.asyncio
async def test_audio_consumer_off_preserves_inputs_without_lookup_or_log(monkeypatch, caplog, capture_enabled):
    from utils.sync import wal_audio_coverage as coverage

    paths = ['synthetic.wav']
    maps = {'synthetic.wav': {'claim': {}, 'offsets': [0, 160]}} if capture_enabled else {}
    monkeypatch.setattr(coverage, 'build_sync_source_frame_maps', lambda *args: maps)
    executor = MagicMock()
    with caplog.at_level(logging.INFO):
        result = await coverage.apply_sync_wal_audio_coverage(
            'u',
            'omi',
            False,
            'pendant',
            ORIGIN,
            {'synthetic.bin': {}},
            paths,
            {},
            run_blocking=executor,
            db_executor=None,
            storage_executor=None,
            cleanup_files=MagicMock(),
        )
    assert result[0] is paths and result[1] is maps and result[2] is False
    executor.assert_not_called()
    assert not caplog.records


def test_excluded_cohort_stays_main_even_with_both_flags_on(frozen, monkeypatch):
    for flag in FLAGS:
        monkeypatch.setenv(flag, 'on')
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', 'someone-else')
    old, _ = frozen
    outputs = []
    row = helpers.live_row()
    incoming = helpers.wal(40, [helpers.reworded(text) for text in helpers.LIVE] + helpers.NEW)
    helpers.prove(incoming, row)
    for module in (old, assignment):
        store = helpers.seeded_store([row])
        result = _intake(module, store, deepcopy(incoming), target_id=helpers.LIVE_ID)
        outputs.append(_bytes({'result': result, 'rows': _rows(store)}))
    assert outputs[0] == outputs[1]
    assert recording_lineage.lineage_resolution_requested('u', ORIGIN, 1500, 1510) is False


@pytest.fixture(autouse=True)
def stable_recording_arrival(monkeypatch):
    from datetime import datetime, timezone
    from database import conversation_recorded_time

    class ArrivalType(type):
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class FixedArrival(datetime, metaclass=ArrivalType):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 20, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(conversation_recorded_time, 'datetime', FixedArrival)
    from database import conversations

    monkeypatch.setattr(conversations, 'datetime', FixedArrival)

"""Execute main and candidate admission; compare real early-clock job documents."""

import ast
from copy import deepcopy
from dataclasses import asdict
from functools import partial
from pathlib import Path
import subprocess
import types

import pytest
from prometheus_client import Counter, CollectorRegistry

from config.policy import BatchUnitPolicy
from tests.unit.test_batch_pipeline_scheduler import MemoryStore

from utils.batch_pipeline import contracts, upload_coalescing
from utils.batch_pipeline.artifacts import ProtectionContext
from routers import batch_pipeline as batch_router

# Main at the review's scope-reduction decision, not the prior Q12-H tree.
MAIN = 'b23851a097739b0a144c60cc4cae54233bc45b76'
ROOT = Path(__file__).resolve().parents[3]
NOW = 1794700800.0


@pytest.fixture(autouse=True)
def ordinary_intake_for_synthetic_audio(monkeypatch):
    # These fixtures use silent audio to exercise ordinary STT admission.
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')


def without_retiring_banner(text):
    # SCA-2965 added a five-line RETIRING comment banner to the retiring legacy modules.
    lines = text.splitlines(keepends=True)
    if lines and lines[0] == '# LIFECYCLE: one-time\n' and any('# RETIRING:' in line for line in lines[:5]):
        return ''.join(lines[5:])
    return text


def main_source(path):
    return subprocess.check_output(['git', 'show', f'{MAIN}:{path}'], cwd=ROOT, text=True)


def main_module(path, monkeypatch):
    name = 'utils.batch_pipeline._q12_main_' + Path(path).stem
    module = types.ModuleType(name)
    module.__package__ = 'utils.batch_pipeline'
    module.__file__ = str(ROOT / path)
    monkeypatch.setitem(__import__('sys').modules, name, module)
    with monkeypatch.context() as scoped:
        if path.endswith('/upload_coalescing.py'):
            scoped.setattr('prometheus_client.Counter', partial(Counter, registry=CollectorRegistry()))
        exec(compile(main_source(path), f'main:{path}', 'exec'), module.__dict__)
    return module


def _top_level_functions(text):
    lines = text.splitlines(keepends=True)
    return {
        node.name: ''.join(lines[min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1 : node.end_lineno])
        for node in ast.parse(text).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_early_placement_and_coverage_implementations_are_main_bytes():
    for path in [
        'backend/utils/batch_pipeline/capture_decode.py',
        'backend/utils/capture/batch_coverage.py',
    ]:
        actual = without_retiring_banner((ROOT / path).read_text())
        if path.endswith('/capture_decode.py'):
            # Exclude only the export and source-frame telemetry. Every byte
            # involved in the actual early-clock decode and placement stays pinned.
            diagnostic = (
                'validated_frame_count = _frame_count\n',
                '            if received_at is None:\n'
                '                unit = replace(unit, source_frames=len(pcm) // 2 - padding_frames)\n',
                '        padding_frames = 0\n',
                '                padding_frames = 0\n',
                '                    padding_frames = 0\n',
                '                padding_frames += gap\n',
            )
            for fragment in sorted(diagnostic, key=len, reverse=True):
                actual = actual.replace(fragment, '')
            # The wav key now comes from the shared decoder's suffix helper, so a
            # '.bin' earlier in the staging path cannot desync expected frames.
            actual = actual.replace(
                'decode_files_to_wav, get_timestamp_from_path, sync_wav_path\n',
                'decode_files_to_wav, get_timestamp_from_path\n',
            ).replace('{sync_wav_path(path): _frame_count(path)', "{path.replace('.bin', '.wav'): _frame_count(path)")
        if path.endswith('/batch_coverage.py'):
            # Only the response now reports custody. Keep all coverage computation pinned.
            actual = actual.replace("def covered_response(*, disposition='covered'):", 'def covered_response():')
            actual = actual.replace("            'audio_disposition': disposition,\n", '')
            # Plan C C11 moved the frame-map builder to utils/capture/frame_maps.py.
            actual = actual.replace(
                'from utils.capture.frame_maps import build_sync_source_frame_maps',
                'from utils.sync.wal_audio_coverage import build_sync_source_frame_maps',
            )
        assert actual == main_source(path), path


@pytest.mark.parametrize(
    ('baseline_path', 'moved_paths', 'excluded'),
    [
        # Plan C C11 deleted pipeline.py; its early-placement helpers moved verbatim.
        # process_segment lost the backfill day cap (#25677); the reprocess callbacks and
        # _finalize_sync_audio_files (fenced audio_files save in test_playback_list_save.py)
        # run after placement.
        (
            'backend/utils/sync/pipeline.py',
            (
                'backend/utils/sync/legacy_segment_core.py',
                'backend/utils/sync/segment_split.py',
            ),
            {
                'process_segment',
                '_reprocess_conversation_after_update',
                '_reprocess_merged_conversations',
                '_finalize_sync_audio_files',
            },
        ),
        (
            'backend/utils/sync/wal_audio_coverage.py',
            ('backend/utils/sync/wal_audio_coverage.py', 'backend/utils/capture/frame_maps.py'),
            {'apply_wal_audio_coverage'},
        ),
    ],
)
def test_moved_early_placement_functions_are_main_bytes(baseline_path, moved_paths, excluded):
    baseline = _top_level_functions(main_source(baseline_path))
    compared = 0
    for path in moved_paths:
        for name, body in _top_level_functions((ROOT / path).read_text()).items():
            if name in excluded or name not in baseline:
                continue
            if path.endswith('/wal_audio_coverage.py'):
                body = body.replace(
                    '        # This is an already decoded/admitted source. A later admission-switch\n'
                    '        # rollback cannot revoke its clock or its exact source-frame proof.\n',
                    '',
                ).replace(
                    'parse_sync_filename_timestamp(wav_path, enforce_window=False)',
                    'parse_sync_filename_timestamp(wav_path)',
                )
            assert body == baseline[name], (path, name)
            compared += 1
    assert compared


@pytest.mark.asyncio
async def test_unmarked_rpc_and_coalescing_documents_equal_main_and_old_readers_accept(monkeypatch):
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'false')
    original = main_module('backend/utils/batch_pipeline/contracts.py', monkeypatch)
    previous_coalescing = main_module('backend/utils/batch_pipeline/upload_coalescing.py', monkeypatch)
    args = ('segment', 'synthetic-owner', 100, 'intake:pending', 1, contracts.Priority.RECENT)
    old, current = original.WorkItem(*args), contracts.WorkItem(*args)
    assert current.to_dict(include_nulls=True) == asdict(old)
    assert original.WorkItem(**current.to_dict(include_nulls=True)) == old

    lease = contracts.LeasedWork(current, 'synthetic-token', 1, 200)
    request = types.SimpleNamespace(
        service=lambda: types.SimpleNamespace(pull=lambda *a, **k: [lease]),
        limit=1,
        capacity=None,
        pool='batch',
    )
    response = await batch_router.pull(request)
    assert response == {'leases': [asdict(original.LeasedWork(old, 'synthetic-token', 1, 200))]}
    assert original.WorkItem(**response['leases'][0]['item']) == old

    members = []

    def enqueue(store, member, key, now):
        members.append(deepcopy(member))
        return None

    monkeypatch.setattr(upload_coalescing.config, 'enabled', lambda: True)
    monkeypatch.setattr(upload_coalescing.config, 'hold_seconds', lambda **k: 60)
    monkeypatch.setattr(upload_coalescing.rows, 'enqueue', enqueue)
    packed = (b'synthetic', 9, 100, 101, 1, 1, ['audio.bin'], 16000)
    for module in (previous_coalescing, upload_coalescing):
        monkeypatch.setattr(module, '_pack', lambda *a: packed)
    arguments = {
        'uid': 'synthetic-owner',
        'job_id': 'job',
        'content_id': 'content',
        'paths': ['audio.bin'],
        'lane': 'fresh',
        'source': 'omi',
        'should_lock': False,
        'conversation_id': 'target',
        'client_device_id': 'pendant',
        'client_platform': 'ios',
        'intake_context': {'recording_session_id': 'session'},
    }
    artifacts = types.SimpleNamespace(stage_audio=lambda *a, **kw: 'gs://synthetic/audio#1')
    for module, seed in ((previous_coalescing, old), (upload_coalescing, current)):
        assert (
            await module.offer(
                object(),
                artifacts,
                seed,
                arguments=arguments,
                context=ProtectionContext('standard', 0),
                language='en',
                policy=BatchUnitPolicy(batch_enabled=True),
                now=100,
            )
            is None
        )
    assert members[0] == members[1]
    assert 'capture_time_trust' not in members[1]['item']
    original.WorkItem(**members[1]['item'])


def test_old_readers_require_reader_first_roll_and_existing_row_partition_fences_sources(monkeypatch):
    old_contract = main_module('backend/utils/batch_pipeline/contracts.py', monkeypatch)
    future = contracts.WorkItem(
        'segment',
        'synthetic',
        NOW,
        'gs://synthetic/audio',
        1,
        contracts.Priority.DEEP,
        conversation_id='receipt-one',
        capture_time_trust='untrusted',
    )
    # New generic jobs must never reach an old CPU constructor/projector.
    with pytest.raises(TypeError, match='capture_time_trust'):
        old_contract.WorkItem(**future.to_dict())
    # Real old readers filter before construction, so direct-constructor
    # rejection above is not an admission capability fence.
    filtered = old_contract.WorkItem(
        **{key: value for key, value in future.to_dict().items() if key in old_contract.WorkItem.__dataclass_fields__}
    )
    assert not hasattr(filtered, 'capture_time_trust')
    assert filtered.capture_at == future.capture_at
    from utils.batch_pipeline import projection

    tree = ast.parse(main_source('backend/utils/batch_pipeline/projection.py'))
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'build_incoming')
    scope = dict(projection.__dict__)
    exec(compile(ast.Module(body=[function], type_ignores=[]), 'old:projection-build', 'exec'), scope)
    binding = contracts.ProjectionBinding('synthetic', 'job', 'content', ('segment',))
    payload = {
        'audio_seconds': 1,
        'speech_seconds': 1,
        'words': [{'word': 'Recovered source.', 'timestamp': [0, 1]}],
        'diarization': {'turns': [{'start': 0, 'end': 1, 'speaker': 'SPEAKER_00'}]},
    }
    old_row = scope['build_incoming'](filtered, binding, payload)
    assert old_row['id'] != future.conversation_id
    assert old_row.get('capture_time_trust') is None and old_row.get('sync_clock_run') is None
    old_overlap = main_module('backend/utils/sync/live_overlap.py', monkeypatch)
    first = {
        'id': 'receipt-one',
        'source': 'omi',
        'client_device_id': 'pendant',
        'sync_clock_run': 'receipt-one',
        'capture_time_trust': 'untrusted',
    }
    second = {**first, 'id': 'receipt-two', 'sync_clock_run': 'receipt-two'}
    ordinary = {key: value for key, value in first.items() if key not in {'sync_clock_run', 'capture_time_trust'}}
    ordinary['id'] = 'ordinary'
    assert old_overlap.compatible_capture(first, first)
    assert not old_overlap.compatible_capture(first, second)
    assert not old_overlap.compatible_capture(first, ordinary)
    assert not old_overlap.compatible_capture(ordinary, first)


def test_existing_gpu_scheduler_filters_unknown_work_fields_but_retains_full_job_trust(monkeypatch):
    old_contract = main_module('backend/utils/batch_pipeline/contracts.py', monkeypatch)
    old_scheduler = main_module('backend/utils/batch_pipeline/scheduler.py', monkeypatch)
    old_scheduler.WorkItem = old_contract.WorkItem
    store = MemoryStore()
    queue = old_scheduler.Scheduler(store)
    work = contracts.WorkItem(
        'future',
        'synthetic',
        NOW,
        'gs://synthetic/audio',
        1,
        contracts.Priority.DEEP,
        conversation_id='receipt-one',
        capture_time_trust='untrusted',
    )
    assert queue.enqueue(work, 0)
    [lease] = queue.pull(1)
    assert not hasattr(lease.item, 'capture_time_trust')  # Existing compute does not need the marker.
    assert queue.complete(old_contract.WorkResult('future', 'gs://synthetic/result'), lease.token, 2)
    row = store.rows['jobs', 'future']
    assert row['capture_time_trust'] == 'untrusted' and row['conversation_id'] == 'receipt-one'
    # The upgraded CPU reader reconstructs full admission provenance after compute.
    recovered = contracts.WorkItem(**{key: row[key] for key in contracts.WorkItem.__dataclass_fields__ if key in row})
    assert recovered.capture_time_trust == 'untrusted'

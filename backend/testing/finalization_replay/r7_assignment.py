"""Measure fresh serving assignment for the archived hold-ON corpus."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import importlib
import json
import re
import socket
from unittest.mock import patch
from uuid import uuid4
import zlib

PRIVACY_COUNTERS = {
    operation: f'batch_pipeline_privacy_document_{operation}' for operation in ('reads', 'writes', 'deletes')
}
_MEMO_TOKEN = re.compile(r'[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}')
UNREADABLE_SCOPE_CASE = 'unreadable-ciphertext-dead-letters'


def seed_matched_unreadable(state, *, binding=None):
    """Install the frozen business row, then inject the archived fault."""
    from google.cloud.firestore_v1._helpers import pbs_for_set_no_merge, pbs_for_update
    from google.cloud.firestore_v1.types import CommitRequest

    from testing.finalization_replay.corpus import pack, seed_document
    from testing.finalization_replay.metrics import suspend_meter

    client = state.client
    if not client._emulator_host or not client.project.startswith('demo-sync-replay-'):
        raise RuntimeError('matched unreadable seed requires the isolated replay emulator')
    seed = seed_document(state.case, state.cid)
    fault = {'transcript_segments': seed['transcript_segments']}
    if 'transcript_segments_compressed' in seed:
        fault['transcript_segments_compressed'] = seed['transcript_segments_compressed']
    readable = dict(seed)
    readable['transcript_segments'] = seed_document({'recording': state.case['recording']}, state.cid)[
        'transcript_segments'
    ]
    readable.pop('transcript_segments_compressed', None)
    if not readable['transcript_segments'] or not isinstance(fault['transcript_segments'], str):
        raise RuntimeError('matched unreadable diagnostic requires a readable recording and archived ciphertext')
    # These are fixture writes. The serving Commit hook would stamp Home
    # metadata on the Go arm's seed and on ciphertext injection.
    commit = client._firestore_api.transport.commit
    path = state.conversation._document_path
    with suspend_meter():
        writes = pbs_for_set_no_merge(path, {**readable, **(binding or {})})
        commit(CommitRequest(database=client._database_string, writes=writes), timeout=5)
        committed = state.conversation.get().to_dict()
        business = {**committed, 'status': readable['status']}
        for field in binding or {}:
            if field != 'status':
                business.pop(field)
        if business != readable:
            different = sorted(
                field for field in business.keys() | readable.keys() if business.get(field) != readable.get(field)
            )
            raise RuntimeError(f'matched unreadable diagnostic did not persist the shared readable row: {different}')
        writes = pbs_for_update(path, fault, None)
        commit(CommitRequest(database=client._database_string, writes=writes), timeout=5)
        injected = state.conversation.get().to_dict()
        if injected != {**committed, **fault}:
            raise RuntimeError('matched unreadable diagnostic changed fields outside the transcript fault')
    digest = sha256(json.dumps(pack(business), sort_keys=True).encode()).hexdigest()
    return injected, {'readable_row_sha256': digest, 'fault_changed_only_transcript': True}


def scope_witness(row):
    scope_index = row.get('recording_speaker_scopes')
    segments = row.get('transcript_segments')
    return {
        'index_present': 'recording_speaker_scopes' in row,
        'index_count': len(scope_index) if isinstance(scope_index, list) else None,
        'creation_provenance': row.get('recording_speaker_scopes_at_creation'),
        'transcript_encoding': type(segments).__name__,
        'plaintext_segments': len(segments) if isinstance(segments, list) else None,
        'scoped_segments': (
            sum(bool(segment.get('speaker_id_scope')) for segment in segments) if isinstance(segments, list) else None
        ),
    }


def privacy_operations(counts):
    return {operation: counts[counter] for operation, counter in PRIVACY_COUNTERS.items()}


def memo_rotation(before, after):
    """Count the fresh token transition witnessed between two snapshots."""
    token = after['fields'].get('memo_token')
    return int(
        after['exists']
        and isinstance(token, str)
        and _MEMO_TOKEN.fullmatch(token) is not None
        and token != before['fields'].get('memo_token')
    )


def _assignment_row(case, state, seed_document, encryption, *, recent_end=None):
    row = seed_document({**case, 'document': case.get('document') or {}}, state.cid)
    if recent_end is not None:
        offset = recent_end - row['finished_at']
        for field in ('created_at', 'started_at', 'finished_at', 'updated_at'):
            if field in row:
                row[field] += offset
    segments = row['transcript_segments']
    if case['name'] == UNREADABLE_SCOPE_CASE:
        segments = seed_document({**case, 'document': {}}, state.cid)['transcript_segments']
    elif row.get('transcript_segments_compressed'):
        if isinstance(segments, str):
            segments = bytes.fromhex(encryption.decrypt(segments, state.uid))
        segments = json.loads(zlib.decompress(segments))
    row['transcript_segments'] = [
        {'id': f'segment-{index}', 'speaker': 'SPEAKER_00', 'speaker_id': 0, **segment}
        for index, segment in enumerate(segments)
    ]
    row.pop('transcript_segments_compressed', None)
    row.pop('sync_content_revision', None)
    row['status'] = 'completed'
    return row


def _assign(ingest, state, row):
    if state.case['name'] != 'revision-two-segment-transcript':
        assigned, created, _ = ingest(state.uid, row)
        if not created:
            raise RuntimeError('fresh sync assignment did not create the conversation')
        return assigned, 1

    first, tail = row['transcript_segments']
    first_end = row['started_at'] + timedelta(seconds=first['end'])
    first_row = {**row, 'finished_at': first_end, 'transcript_segments': [first]}
    assigned, created, _ = ingest(state.uid, first_row)
    if not created or assigned['sync_content_revision'] != 1:
        raise RuntimeError('first assignment did not create revision one')
    start = tail['start']
    tail_row = {
        **row,
        'id': f'{state.cid}-tail',
        'started_at': row['started_at'] + timedelta(seconds=start),
        'transcript_segments': [{**tail, 'start': 0, 'end': tail['end'] - start}],
    }
    assigned, created, _ = ingest(state.uid, tail_row, target_id=state.cid)
    if created:
        raise RuntimeError('second assignment created a different conversation')
    return assigned, 2


def assignment_index_snapshot(user):
    """Capture the post-assignment index without charging the serving meter."""
    metrics = importlib.import_module('testing.finalization_replay.metrics')
    with metrics.suspend_meter():
        return {
            document.id: [
                {
                    key: value.astimezone(timezone.utc).isoformat() if isinstance(value, datetime) else value
                    for key, value in entry.items()
                }
                for entry in document.to_dict()['entries']
            ]
            for document in user.collection('sync_assignment').stream()
        }


def measure_assignment(cases, side):
    # Resolve these modules only once the child has selected its backend root.
    firestore = importlib.import_module('google.cloud.firestore')
    auth = importlib.import_module('google.auth.credentials')
    fixtures = importlib.import_module('testing.store_fixtures')
    driver = importlib.import_module('testing.finalization_replay.driver')
    corpus = importlib.import_module('testing.finalization_replay.corpus')
    metrics = importlib.import_module('testing.finalization_replay.metrics')
    providers = importlib.import_module('testing.finalization_replay.providers')
    state_module = importlib.import_module('testing.finalization_replay.state')
    attribution = importlib.import_module('testing.finalization_replay.read_sources')
    env = importlib.import_module('testing.replay_harness.env')
    metrics.install_firestore_meter()
    client = firestore.Client(project=f'demo-sync-replay-{uuid4().hex[:12]}', credentials=auth.AnonymousCredentials())
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
    results = []
    with ExitStack() as cleanup, providers.provider_server() as server:
        cleanup.callback(client.close)
        cleanup.callback(driver._clear, client)
        url = f'http://127.0.0.1:{server.server_port}'
        with (
            patch.object(fixtures, '_emulator_client', lambda: client),
            env.replay_environment(driver._ReplayKey(corpus.DEFAULT_TEST_KEY, client.project, url)),
            providers.allow_provider_port(server.server_port, connect, connect_ex),
        ):
            encryption = importlib.import_module('utils.encryption')
            lifecycle = importlib.import_module('utils.conversations.lifecycle')
            minimum = importlib.import_module('utils.conversations.deterministic_minimum')
            conversation = importlib.import_module('models.conversation')
            hold = importlib.import_module('utils.sync.processing_hold')
            if not hold.enabled():
                raise RuntimeError('R7 assignment requires processing hold ON')
            if side == 'go':
                rollout = importlib.import_module('utils.rollout.go_finalization_admission')
                # Exercise the current selection logic with a closed switch
                # and empty fixture allowlist. No Workerd URL is installed.
                cleanup.enter_context(patch.object(rollout, '_switch', rollout._Switch(lambda: None)))
                cleanup.enter_context(patch.object(rollout.policy, 'in_rollout_cohort', return_value=False))
            for case in cases:
                state = state_module.CaseState(client, case)
                state.read_sources = attribution.ReadSources()
                state.user.set(
                    {
                        'data_protection_level': (case.get('document') or {}).get('data_protection_level', 'standard'),
                        'byok': {'active': bool(case.get('own_key'))},
                    }
                )
                server.state = state
                server.errors.clear()
                row = _assignment_row(case, state, corpus.seed_document, encryption)
                row['structured'] = minimum.build_deterministic_minimum_structured(
                    conversation.CreateConversation.model_validate(row), uid=state.uid
                ).model_dump()
                privacy_before = state.batch_privacy_snapshot()
                with metrics.measure(state):
                    assigned, revision = _assign(lifecycle.ingest_sync_conversation, state, row)
                privacy_after = state.batch_privacy_snapshot()
                stored = state.conversation.get().to_dict()
                if server.errors or assigned['id'] != state.cid or assigned['sync_content_revision'] != revision:
                    raise RuntimeError(f"invalid assignment observation for {case['name']}")
                if stored.get('go_finalization_custody') or stored.get('finalization_engine') in {'pending', 'go'}:
                    raise RuntimeError(f"assignment admitted Go with the closed switch for {case['name']}")
                counts = state.firestore_operations
                results.append(
                    {
                        'case': case['name'],
                        'assignment_index': assignment_index_snapshot(state.user),
                        'reads': counts['document_reads'] + counts['query_documents'],
                        'writes': counts['writes'],
                        'deletes': counts['deletes'],
                        'provider_calls': len(state.provider_calls),
                        'privacy_operations': privacy_operations(counts),
                        'memo_rotations_observed': memo_rotation(privacy_before, privacy_after),
                        'hold_pending': bool((stored.get(hold.FIELD) or {}).get('pending_since')),
                        'reads_by_path_and_call_site': state.read_sources.rows(),
                        **(
                            {
                                'scope_witness': {
                                    'assignment_input': scope_witness(row),
                                    'committed': scope_witness(stored),
                                }
                            }
                            if case['name'] == UNREADABLE_SCOPE_CASE
                            else {}
                        ),
                    }
                )
    return results

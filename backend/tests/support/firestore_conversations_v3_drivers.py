"""Execute recording-builder and sweeper query shapes without external effects."""

from datetime import datetime, timedelta
from importlib import import_module
from unittest.mock import patch

from tests.support.firestore_query_drivers import (
    CoveredByEntry,
    DriverEntry,
    SHAPE_UID,
    FROZEN_NOW,
    FROZEN_LATER,
    ref_collection,
    ref_transaction,
)
from utils.other.list_budget import ListReadBudget


def _pending_source(client, combo, trial):
    if combo.get('conversation_id'):
        return
    client.queue_results(
        [
            client.snapshot(
                f'users/{SHAPE_UID}/conversations/source',
                {
                    'id': 'source',
                    'recording': True,
                    'started_at': FROZEN_NOW,
                    'finished_at': FROZEN_NOW,
                    'status': 'completed',
                },
            )
        ]
    )


def _settlement_held(client, combo, trial):
    # A source held until a future settlement deadline: has_pending then looks for owed work in pending order.
    client.queue_results(
        [
            client.snapshot(
                f'users/{SHAPE_UID}/conversations/held',
                {'v3_pending': True, 'v3_pending_since': FROZEN_LATER, 'v3_settle_until': FROZEN_LATER},
            )
        ]
    )


def _finish_source(client, combo, trial):
    client.queue_results(
        [
            client.snapshot(
                f'users/{SHAPE_UID}/conversations/source',
                {
                    'source': 'omi',
                    'recording': True,
                    'created_at': FROZEN_NOW,
                    'started_at': FROZEN_NOW,
                    'finished_at': FROZEN_NOW,
                    'status': 'completed',
                    'external_data': {'recording_session_id': 'shape-session'},
                },
            )
        ]
    )


def _named_finish_sources(client, combo, trial):
    """A just-sealed capture, and another that fed an ended window; Finish may name either one."""
    base = f'users/{SHAPE_UID}/conversations'
    capture = {
        'source': 'omi',
        'recording': True,
        'created_at': FROZEN_NOW,
        'started_at': FROZEN_NOW,
        'finished_at': FROZEN_NOW,
        'status': 'completed',
        'external_data': {'recording_session_id': 'shape-session'},
    }
    client.documents[f'{base}/source'] = capture
    client.documents[f'{base}/tail'] = {
        **capture,
        'claims': [{'conversation_id': 'window', 'start': FROZEN_NOW, 'end': FROZEN_NOW}],
    }
    client.documents[f'{base}/window'] = {
        'v3_derived': True,
        'started_at': FROZEN_NOW,
        'finished_at': FROZEN_NOW,
        'status': 'processing',
        'v3_recording_ids': ['tail'],
    }


def _live_window_finish(client, combo, trial):
    """A live window whose tail sealed with its last speech; the recent-source scan runs on the Finish."""
    base = f'users/{SHAPE_UID}/conversations'
    client.documents[f'{base}/window'] = {
        'v3_derived': True,
        'started_at': FROZEN_NOW,
        'finished_at': FROZEN_NOW,
        'status': 'in_progress',
        'tile_state': 'live',
        'v3_recording_ids': ['tail'],
    }
    client.documents[f'{base}/tail'] = {
        'source': 'omi',
        'recording': True,
        'created_at': FROZEN_NOW,
        'started_at': FROZEN_NOW,
        'finished_at': FROZEN_NOW,
        'status': 'completed',
        'external_data': {'recording_session_id': 'shape-session'},
        'claims': [{'conversation_id': 'window', 'start': FROZEN_NOW, 'end': FROZEN_NOW}],
    }


def _finish_clock(client):
    """The cut is fresh, so the predecessor read runs."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return FROZEN_NOW

    return patch('database.conversations_v3_finish_predecessors.datetime', Clock)


def _successor_clock(client):
    """The seal is fresh, so the reconnect lookup runs as well as the rotation one."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return FROZEN_NOW

    return patch('database.conversations_v3.datetime', Clock)


def _pick_none(rows, now):
    return None


def _decode(client):
    return patch('database.conversations_v3.decode_row', side_effect=lambda uid, snapshot: snapshot.to_dict())


def _transaction_without_rpc(client):
    # The driver loads the target under its outbound-network guard.
    target = import_module('database.conversations_v3_live')
    return patch.object(target.firestore, 'transactional', side_effect=lambda fn: fn)


def _prod_stage(client):
    # The jobs collection is named by the sync stage; the shape is the same for prod and dev.
    return patch('utils.sync.stage.current_stage', return_value='prod')


def entries():
    return (
        DriverEntry(
            'database.conversations_v3_context.earlier_titles',
            base={'uid': SHAPE_UID, 'start': FROZEN_NOW, 'end': FROZEN_LATER},
            neutrals={'budget': (ListReadBudget(deadline_monotonic=10**30, max_documents=53), 'RPC/read budget only')},
        ),
        DriverEntry(
            'database.conversations_v3.clear_terminal_pending',
            base={'uid': SHAPE_UID, 'token': 'shape-token'},
            neutrals={
                'lease_row': (
                    None,
                    'the lease document the claim read; skips a fenced point-read transaction, no query',
                ),
            },
            setup=_pending_source,
            patchers=(
                _transaction_without_rpc,
                lambda client: patch(
                    'database.conversations_v3.run_preloaded_transaction_with_contention_retry',
                    return_value=None,
                ),
            ),
        ),
        DriverEntry(
            'database.conversations_v3.load',
            base={'uid': SHAPE_UID},
            domains={'conversation_id': [None, 'source'], 'pending_limit': [32, 8, 1]},
            neutrals={
                'unlocked_page': (None, 'bounds indexed point reads; source and neighbor query shapes are unchanged'),
                'unlocked_limit': (None, 'caps indexed point reads; adds no query shape'),
                'lease_token': (None, 'names the lease the allowance charge must match; adds no query shape'),
                'lease_state': (None, 'the lease document the claim read; replaces a point read, adds no query shape'),
                'pending_page': (None, 'rows the terminal scan read with this same pending query; adds no query shape'),
                'batch_gets': (False, 'batches indexed point reads of source rows; adds no query shape'),
                'sibling_reads': (None, 'the pass allowance of held-sibling reads; adds no query shape'),
            },
            setup=_pending_source,
            patchers=(_decode,),
        ),
        DriverEntry(
            'database.conversations_v3._hold_for_pending_siblings',
            base={
                'coll': ref_collection(f'users/{SHAPE_UID}/conversations'),
                'recordings': {
                    'held': {
                        'id': 'held',
                        'started_at': FROZEN_NOW,
                        'finished_at': FROZEN_NOW + timedelta(seconds=120),
                        'v3_settle_until': FROZEN_LATER,
                        'sync_content_revision': 1,
                        'client_device_id': 'ios_0123abcd',
                        'claims': [],
                    }
                },
                'unreadable': {},
                'quarantined': frozenset(),
                'budget': import_module('utils.conversations.v3').SiblingReads(),
                'now': FROZEN_NOW,
                'silence_gap': timedelta(seconds=300),
                'lock_delay': timedelta(seconds=300),
                'margin': timedelta(minutes=20),
                'skip_terminal': False,
            },
            patchers=(_decode,),
        ),
        DriverEntry(
            'database.conversations_v3._hold_for_pending_units',
            base={
                'uid': SHAPE_UID,
                'recordings': {
                    'held': {
                        'id': 'held',
                        'started_at': FROZEN_NOW,
                        'finished_at': FROZEN_NOW + timedelta(seconds=120),
                        'v3_settle_until': FROZEN_LATER,
                        'sync_content_revision': 1,
                        'client_device_id': 'ios_0123abcd',
                        'claims': [],
                        'v3_speech_landed_at': FROZEN_NOW - timedelta(hours=1),
                    }
                },
                'budget': import_module('utils.conversations.v3').SiblingReads(),
                'now': FROZEN_NOW,
                'silence_gap': timedelta(seconds=300),
                'lock_delay': timedelta(seconds=300),
            },
            patchers=(_prod_stage,),
        ),
        DriverEntry(
            'database.conversations_v3._pending_unit_in',
            base={
                'uid': SHAPE_UID,
                'budget': import_module('utils.conversations.v3').SiblingReads(),
                'windows': (
                    (FROZEN_NOW - timedelta(minutes=35), FROZEN_NOW),
                    (FROZEN_NOW + timedelta(seconds=110), FROZEN_NOW + timedelta(seconds=420)),
                ),
                'rows': [{'client_device_id': 'ios_0123abcd', 'source': 'omi'}],
                'left': FROZEN_NOW,
                'right': FROZEN_NOW + timedelta(seconds=120),
                'now': FROZEN_NOW,
                'silence_gap': timedelta(seconds=300),
            },
            patchers=(_prod_stage,),
        ),
        DriverEntry(
            'database.conversations_v3._admitted_units',
            base={
                'uid': SHAPE_UID,
                'left': FROZEN_NOW.timestamp() - 2100,
                'right': FROZEN_NOW.timestamp() + 420,
                'limit': 16,
                'timeout': 3.0,
            },
            domains={'after': [None, (FROZEN_NOW.timestamp(), 'shape-segment')]},
            patchers=(_prod_stage,),
        ),
        DriverEntry(
            'database.conversations_v3._pending_sibling',
            base={
                'coll': ref_collection(f'users/{SHAPE_UID}/conversations'),
                'recordings': {},
                'unreadable': {},
                'quarantined': frozenset(),
                'budget': import_module('utils.conversations.v3').SiblingReads(deadline=float('inf')),
                'device': 'ios_0123abcd',
                'spans': [(FROZEN_NOW, FROZEN_NOW + timedelta(seconds=120))],
                'left': FROZEN_NOW - timedelta(minutes=20),
                'right': FROZEN_NOW + timedelta(minutes=22),
                'silence_gap': timedelta(seconds=300),
                'lock_delay': timedelta(seconds=300),
                'skip_terminal': False,
            },
        ),
        DriverEntry(
            'database.conversations_v3_finish_predecessors.attach',
            base={
                'coll': ref_collection(f'users/{SHAPE_UID}/conversations'),
                'recordings': {
                    'finish': {
                        'id': 'finish',
                        'started_at': FROZEN_NOW,
                        'finished_at': FROZEN_NOW,
                        'v3_manual_end': True,
                        'external_data': {'recording_origin_id': 'shape-origin'},
                    }
                },
                'existing': {},
            },
            patchers=(_finish_clock,),
        ),
        DriverEntry(
            'database.conversations_v3._mark_successor_pending',
            neutrals={'uid': (SHAPE_UID, 'names the ledger document a closed successor reads; no query')},
            base={'coll': ref_collection(f'users/{SHAPE_UID}/conversations')},
            domains={
                'recordings': [
                    {  # rotation: main's lookup after the latest recording
                        'source': {
                            'id': 'source',
                            'started_at': FROZEN_NOW,
                            'finished_at': FROZEN_NOW,
                            'transcript_segments': [{'text': 'shape', 'start': 0, 'end': 1}],
                            'v3_rotation_cap_seconds': 300.0,
                        }
                    },
                    {  # a seal that cut live speech: the window lookup anchored at its last line
                        'source': {
                            'id': 'source',
                            'status': 'completed',
                            'started_at': FROZEN_NOW - timedelta(seconds=60),
                            'finished_at': FROZEN_NOW,
                            'record_sealed_at': FROZEN_NOW.timestamp(),
                            'client_device_id': 'ios_0a1b2c3d',
                            'record_lane_owner': 'batch_live_v1',
                            'transcript_segments': [{'text': 'shape', 'start': 0, 'end': 59}],
                        }
                    },
                ]
            },
            patchers=(_successor_clock,),
        ),
        DriverEntry(
            'database.conversations_v3.load_derive',
            base={'uid': SHAPE_UID, 'since': FROZEN_NOW, 'until': FROZEN_LATER, 'run_id': 'shape-run'},
            domains={'rederive': [False, True]},
        ),
        DriverEntry(
            'database.conversations_v3_rederive.load_live_rederive',
            base={'uid': SHAPE_UID, 'since': FROZEN_NOW, 'until': FROZEN_LATER, 'run_id': 'shape-run'},
        ),
        DriverEntry(
            'database.conversations_v3.backfill_window_metadata',
            base={'uid': SHAPE_UID, 'since': FROZEN_NOW, 'until': FROZEN_LATER},
        ),
        DriverEntry(
            'database.conversations_v3_live.recent_windows',
            base={'uid': SHAPE_UID, 'now': FROZEN_NOW, 'max_idle': timedelta(hours=2)},
            domains={'finished_before': [None, FROZEN_NOW]},
            neutrals={'max_rows': (200, 'read bound only')},
        ),
        DriverEntry(
            'database.conversations_v3_live.live_window',
            base={'uid': SHAPE_UID, 'now': FROZEN_NOW, 'max_idle': timedelta(hours=2)},
            neutrals={'pick': (_pick_none, 'row selection only; no window is live, so both bands read')},
        ),
        DriverEntry(
            'database.conversations_v3_live.live_window_lookup',
            base={'uid': SHAPE_UID, 'now': FROZEN_NOW, 'max_idle': timedelta(hours=2)},
            neutrals={'pick': (_pick_none, 'row selection only; no window is live, so both bands read')},
        ),
        DriverEntry(
            'database.conversations_v3_live.request_recording_finish',
            base={'uid': SHAPE_UID, 'now': FROZEN_NOW},
            setup=_finish_source,
            patchers=(_transaction_without_rpc,),
        ),
        DriverEntry(
            'database.conversations_v3_live.request_named_finish',
            base={'uid': SHAPE_UID, 'now': FROZEN_NOW},
            domains={'named_id': ['source', 'window']},
            neutrals={'strict': (True, 'refuses a superseded capture after the same reads; no query changes')},
            setup=_named_finish_sources,
            patchers=(_transaction_without_rpc,),
        ),
        DriverEntry(
            'database.conversations_v3_live.request_finish',
            base={'uid': SHAPE_UID, 'window_id': 'window', 'now': FROZEN_NOW},
            domains={'newer_capture': [False, True]},
            setup=_live_window_finish,
            patchers=(_transaction_without_rpc,),
        ),
        CoveredByEntry(
            'database.conversations_v3_live._live_window_or_deleting',
            covered_by=(
                'database.conversations_v3_live.request_recording_finish',
                'database.conversations_v3_live.request_named_finish',
            ),
            reason='Both recording-scoped Finish transactions run the same live-window recheck before any write.',
        ),
        CoveredByEntry(
            'database.conversations_v3_live._recent_finish_sources',
            covered_by=(
                'database.conversations_v3_live.request_recording_finish',
                'database.conversations_v3_live.request_named_finish',
                'database.conversations_v3_live.request_finish',
            ),
            reason='Every Finish transaction that looks past its window tail scans the same bounded source query.',
        ),
        DriverEntry(
            'database.conversations_v3.merge_donors_have_tasks',
            base={'uid': SHAPE_UID, 'donor_ids': ['donor-one', 'donor-two']},
            domains={'transaction': [None, ref_transaction()]},
        ),
        DriverEntry(
            'database.conversations_v3.pending_backfill_processing',
            base={'uid': SHAPE_UID},
            domains={'after': [None, 'last-foreign']},
            neutrals={'deadline': (float('inf'), 'RPC deadline only; an expired budget issues no query')},
        ),
        DriverEntry('database.conversations_v3.backfill_run_documents', base={'uid': SHAPE_UID, 'run_id': 'shape-run'}),
        DriverEntry('database.conversations_v3_backfill_runs.list_runs', base={'uid': SHAPE_UID}),
        DriverEntry(
            'database.conversations_v3_backfill_runs.list_priors', base={'uid': SHAPE_UID, 'run_id': 'shape-run'}
        ),
        DriverEntry('database.conversations_v3_backfill_runs._live_run_ids', base={'uid': SHAPE_UID}),
        DriverEntry(
            'database.conversations_v3_backfill_runs.purge_conversation_priors',
            base={'uid': SHAPE_UID, 'conversation_ids': ['shape-conversation'], 'reason': 'deleted'},
            neutrals={'keep_level': (None, 'only filters which existing prior documents are stubbed; no query shape')},
        ),
        DriverEntry('database.conversations_v3_backfill_runs.pending_starts', base={'limit': 20}),
        DriverEntry('database.conversations_v3_processing.pending_created', base={'uid': SHAPE_UID}),
        DriverEntry('database.conversations_v3_processing.pending_memory', base={'uid': SHAPE_UID}),
        # Owner-level End instants (flag end_open_conversation): single-field range reads on the cut time.
        DriverEntry('database.conversations_v3_manual_cuts.around', base={'uid': SHAPE_UID, 'at': FROZEN_NOW}),
        DriverEntry('database.conversations_v3_manual_cuts.load', base={'uid': SHAPE_UID, 'since': FROZEN_NOW}),
        # The live tail kept with an End (flag live_words_cascade): single-field reads on the cut time.
        DriverEntry('database.conversations_v3_manual_cuts.tail', base={'uid': SHAPE_UID, 'at': FROZEN_NOW}),
        DriverEntry('database.conversations_v3_manual_cuts.clear_tail', base={'uid': SHAPE_UID, 'at': FROZEN_NOW}),
        DriverEntry(
            'database.conversations_v3_manual_cuts.clear_tails_before', base={'uid': SHAPE_UID, 'before': FROZEN_NOW}
        ),
        DriverEntry(
            'utils.conversations.v3.service.has_pending',
            base={'uid': SHAPE_UID},
            # FROZEN_NOW is before the held source's deadline (its owed-work read runs); None is the clock, after it.
            domains={'deferred': [(), ('preview-source',)], 'now': [None, FROZEN_NOW]},
            setup=_settlement_held,
        ),
        DriverEntry(
            'utils.conversations.v3.service._has_owed_work',
            base={'uid': SHAPE_UID, 'now': FROZEN_NOW},
            domains={'deferred': [(), ('preview-source',)]},
            setup=_settlement_held,
        ),
        DriverEntry('utils.conversations.v3.service.pending_processing', base={'uid': SHAPE_UID}),
        DriverEntry('utils.conversations.v3.service.sweep'),
        CoveredByEntry(
            'utils.conversations.v3.memory.redrive_pending',
            covered_by=('utils.conversations.v3.service.sweep',),
            reason='The scheduled v3 sweep always reads the pending-memory collection group.',
        ),
        DriverEntry('utils.conversations.v3.service.measure_legacy_users'),
    )

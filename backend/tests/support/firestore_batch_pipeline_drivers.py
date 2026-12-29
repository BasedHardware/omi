"""Executable query coverage for the dormant batch pipeline's stage namespaces."""

from datetime import datetime, timezone
from itertools import cycle
from types import SimpleNamespace
from unittest.mock import patch

from tests.support.firestore_query_drivers import DriverEntry, CoveredByEntry, CallerProfile, ref_collection


def _repair_age_orders(client):
    from config import refactor_modes

    return patch.object(refactor_modes, 'record_seal_repair_age_order', side_effect=cycle((False, True)))


def _fixed_random_row(client):
    from database import batch_pipeline_projection_followup_clock

    return patch.object(batch_pipeline_projection_followup_clock.secrets, 'token_hex', lambda size: '8' * (2 * size))


def entries():
    namespaces = ['batch_pipeline_prod', 'batch_pipeline_dev']
    return (
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.protected_retries',
            covered_by=('database.batch_pipeline_store.protected_capture_page',),
            reason='thin adapter forwards the bounded capture-clock builder with the owning namespace and transaction',
            expect_observed=False,
            body_digest='b55d2960c94057cb8df9b9cdd2e7728b6af63728bc0a2cb6f5bd333efed443a2',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.protected_ready',
            covered_by=('database.batch_pipeline_store.protected_capture_page',),
            reason='thin adapter forwards the bounded capture-clock builder with the owning namespace and transaction',
            expect_observed=False,
            body_digest='c722019b927498cd74c6d5c4d3e52506c4e1318ef5ae74da4ddd17af978ae564',
        ),
        DriverEntry(
            'database.batch_pipeline_store.protected_capture_page',
            domains={'namespace': namespaces, 'after': [None, [2900000.0, 'previous']]},
            profiles=(
                CallerProfile('ready', {'state': ['ready'], 'owner_key': ['owner-hash'], 'priority': [1, 2]}),
                CallerProfile('retry', {'state': ['retry'], 'owner_key': [None], 'priority': [None]}),
            ),
            neutrals={
                'now': (3000000.0, 'capture window only'),
                'limit': (25, 'bounded page only'),
                'transaction': (None, 'transaction binding only'),
            },
        ),
        DriverEntry(
            'database.missing_target_placement_reads.committed_between',
            domains={'namespace': namespaces},
            base={'owner_key': 'owner-hash', 'start': 2000000000.0, 'end': 2000001800.0},
        ),
        DriverEntry(
            'utils.batch_pipeline.record_wal_cleanup._due',
            domains={'namespace': namespaces},
            neutrals={'now': (2000000000.0, 'single-field cleanup deadline only')},
        ),
        DriverEntry(
            'database.record_wal_capacity.pending_sample',
            domains={'namespace': namespaces},
        ),
        DriverEntry(
            'database.batch_pipeline_delivered_share.delivered_share_page',
            domains={'namespace': namespaces},
            neutrals={
                'now': (2000000000.0, 'fixed cohort clock; no shape change'),
                'limit': (5000, 'bounded page size only'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_fresh_guard.fresh_committed_counts',
            domains={'namespace': namespaces},
            neutrals={'now': (2000000000.0, 'fixed cohort clock; no shape change')},
        ),
        DriverEntry(
            'database.batch_pipeline_coalescing.due',
            domains={
                'namespace': namespaces,
                'producer_enabled': [False, True],
                'after': [None, {'scan_at': 1.0, 'id': 'synthetic-cursor'}],
            },
            neutrals={'now': (3000000.0, 'immutable release/lease deadline operand only')},
        ),
        CoveredByEntry(
            'database.record_custody_receipts.prune',
            covered_by=('database.record_custody_receipts.expired_page',),
            reason='bounded cleanup delegates its only query to expired_page; deletes use document batches',
            expect_observed=False,
            body_digest='a01ec56fc4132450ccd96a0eb11f59bfbdfdb8e7760e8c8d565f11ccd3af8e23',
        ),
        DriverEntry(
            'database.record_custody_receipts.expired_page',
            neutrals={
                'now': (2000000000.0, 'expiry cutoff only'),
                'budget': (
                    SimpleNamespace(check=lambda: None, timeout=lambda maximum=10: maximum),
                    'RPC deadline only',
                ),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_record_dead_letter.record_dead_letter_stock',
            domains={'namespace': namespaces},
        ),
        DriverEntry(
            'utils.record_projection_rebuild._page',
            base={'collection': ref_collection('record_projection_rebuild_jobs')},
            domains={
                'floor': [None, datetime(2026, 10, 1, tzinfo=timezone.utc)],
                'after': [None, {'requested_at': datetime(2026, 10, 2, tzinfo=timezone.utc), 'id': 'synthetic-cursor'}],
            },
            neutrals={
                'top': (datetime(2026, 10, 3, tzinfo=timezone.utc), 'fixed newest marker time; no shape change'),
                'limit': (50, 'bounded page size only'),
                'timeout': (10, 'RPC deadline only'),
            },
        ),
        DriverEntry(
            'utils.playback_check._draw',
            neutrals={
                'moment': (datetime(2026, 10, 1, tzinfo=timezone.utc), 'random draw start only'),
                'end': (datetime(2026, 10, 2, tzinfo=timezone.utc), 'finished-row cutoff only'),
                'timeout': (10, 'RPC deadline only'),
            },
        ),
        DriverEntry(
            'utils.record_projection_rebuild.run_sweep',
            neutrals={
                'budget': (SimpleNamespace(timeout=lambda: 10), 'RPC deadline only'),
                'report': ({}, 'aggregate output accumulator only'),
            },
        ),
        DriverEntry(
            'database.record_seal_worker.pending_page',
            domains={'namespace': namespaces, 'after': [None, (datetime(2026, 10, 1, tzinfo=timezone.utc), 'pending')]},
            neutrals={
                'horizon': (datetime(2026, 11, 1, tzinfo=timezone.utc), 'finite pass cutoff only'),
                'limit': (64, 'bounded page size only'),
            },
        ),
        DriverEntry(
            'utils.batch_pipeline.record_seal_cluster_repair.discover',
            domains={
                'after': [
                    None,
                    {
                        'path': 'users/synthetic/conversations/old',
                        'finished_at': datetime(2026, 10, 1, tzinfo=timezone.utc),
                    },
                ]
            },
            neutrals={
                'budget': (SimpleNamespace(check=lambda: None, timeout=lambda: 10), 'RPC deadline only'),
                'max_rows': (1024, 'in-memory candidate cap only'),
                'max_scan': (10000, 'aggregate scan bound only'),
                'shard': (0, 'local canonical hash partition; no query shape change'),
                'shards': (1, 'local canonical hash partition; no query shape change'),
                'advance_rows': (1024, 'resume checkpoint only; no filter or ordering change'),
                'selected_cursors': (None, 'output-only selected metadata; no filter or ordering change'),
            },
        ),
        DriverEntry(
            'utils.batch_pipeline.record_seal_cluster_repair.discover_jobs',
            trials=2,
            patchers=(_repair_age_orders,),
            domains={
                'urgent': [False, True],
                'fresh': [False, True],
                'newest': [False, True],
                'after': [
                    None,
                    {
                        'path': 'batch_pipeline_prod_jobs/old',
                        'finished_at': datetime(2026, 10, 1, tzinfo=timezone.utc),
                    },
                    {
                        'path': 'batch_pipeline_prod_jobs/old',
                        'enqueued_at': 1.0,
                        'horizon': datetime(2026, 10, 1, tzinfo=timezone.utc),
                    },
                ],
            },
            neutrals={
                'shard': (0, 'local canonical hash partition; no query shape change'),
                'shards': (1, 'local canonical hash partition; no query shape change'),
                'budget': (SimpleNamespace(check=lambda: None, timeout=lambda: 10), 'RPC deadline only'),
                'max_rows': (8, 'in-memory candidate cap only'),
                'max_scan': (128, 'aggregate scan bound only'),
                'selected_cursors': (None, 'output-only selected metadata; no filter or ordering change'),
                'invalid_clock_counts': (None, 'content-free aggregate output only; no query shape change'),
                'progress': (lambda _: None, 'content-free fallback diagnostic only'),
                'metric_ages': (None, 'output-only validated gauge samples; no filter or ordering change'),
                'exclude': (frozenset(), 'in-memory deduplication only; no query shape change'),
            },
        ),
        CoveredByEntry(
            'database.record_pushd_inventory.marked_conversations',
            covered_by=(
                'database.record_pushd_inventory.inventory_count',
                'database.record_pushd_inventory.marked_paths',
            ),
            reason='shared builder executed by the count and projected path drivers',
            expect_observed=False,
            body_digest='d68bf7d9b962eaa98138a2c3ad4b95949d05314c527241e4ab12ba1f528687b4',
        ),
        DriverEntry(
            'database.record_pushd_inventory.count_receipt',
            neutrals={'clock': (lambda: 100.0, 'receipt timestamp'), 'timeout': (10, 'RPC deadline only')},
        ),
        DriverEntry(
            'database.record_pushd_inventory.inventory_count',
            neutrals={'timeout': (10, 'RPC deadline only')},
        ),
        DriverEntry(
            'database.record_pushd_inventory.marked_paths',
            neutrals={'timeout': (10, 'RPC deadline only')},
        ),
        DriverEntry(
            'utils.batch_pipeline.record_seal_sweeper.discover_pending',
            # SCA-7909: the run pages past parked rows; the cursor is the implicit (available_at, __name__) order.
            domains={'namespace': namespaces, 'after': [None, (0.0, 'synthetic-cursor')]},
            neutrals={
                'budget': (None, 'RPC timeout and retry only; no filter or ordering change'),
                'limit': (32, 'bounded discovery page size only'),
                'keyed': (False, 'result projection only; no filter or ordering change'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_store.ready_for_capacity',
            # cap=None is the kill-switch-off (uncapped) shape; an int adds only a limit (SCA-6363).
            domains={'namespace': namespaces, 'priority': [0, 1, 2, 3], 'cap': [None, 1968], 'since': [None, 0.5]},
            neutrals={'now': (1.0, 'availability cutoff only')},
        ),
        DriverEntry(
            'utils.batch_pipeline.claimable_ready.due_rows',
            domains={'namespace': namespaces},
            neutrals={
                'now': (2000000000.0, 'availability cutoff only'),
                'transaction': (None, 'read-only snapshot binding only'),
                'timeout': (10, 'RPC deadline only'),
            },
        ),
        DriverEntry(
            'utils.batch_pipeline.live_ready.sample_live_ready',
            domains={'namespace': namespaces},
            neutrals={'now': (2000000000.0, 'fixed sample clock; query cutoffs only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.ready_for_capacity',
            covered_by=('database.batch_pipeline_store.ready_for_capacity',),
            reason='thin adapter forwards the client, namespace, priority, availability cutoff and count cap',
            expect_observed=False,
            body_digest='bc3e99b5cb4b5c16a5798c797c156c0a2c64161d5f5ae37b2466365ddb10e9fa',
        ),
        DriverEntry(
            'database.batch_pipeline_store.oldest_admissible_ready',
            domains={'namespace': namespaces, 'priority': [0, 1, 2, 3]},
            neutrals={'now': (1.0, 'admissibility cutoff applied in memory only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.oldest_admissible_ready',
            covered_by=('database.batch_pipeline_store.oldest_admissible_ready',),
            reason='thin adapter forwards the client, namespace, priority and admissibility cutoff',
            expect_observed=False,
            body_digest='293687cc6708d7ab2f673cb2984e6bb8cbfe581fa526db8c1040fd011dc00107',
        ),
        DriverEntry(
            'database.batch_pipeline_store.aged_ready',
            domains={'namespace': namespaces, 'after': [None, (0.0, 'synthetic-cursor')]},
            neutrals={
                'now': (1.0, 'due-clock bound operand only'),
                'limit': (100, 'bounded page size only'),
            },
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.aged_ready',
            covered_by=('database.batch_pipeline_store.aged_ready',),
            reason='thin adapter forwards the client, namespace, cutoff, page bound and page cursor',
            expect_observed=False,
            body_digest='6abad08ce99a709aa262fa609c2c64274f92f2522a28585d3fb0dfab5633ebe4',
        ),
        DriverEntry(
            'utils.batch_pipeline.zero_span_sample._latest_before',
            domains={'recording': [True, False]},
            base={'conversations': ref_collection('users/synthetic-owner/conversations'), 'end': 2000000000.0},
            neutrals={'rpc': ({}, 'read-only transaction, RPC timeout and retry settings only')},
        ),
        DriverEntry(
            'utils.batch_pipeline.redrive_scope.owner_jobs',
            base={'collection': ref_collection('batch_pipeline_prod_jobs'), 'uid': 'synthetic-owner'},
            neutrals={
                'page_size': (200, 'bounded page size only'),
                'read_budget': (20000, 'aggregate scan bound only'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_shadow.pool_busy',
            domains={'namespace': namespaces},
            neutrals={'now': (7200.0, 'lease, retry and recording-window timestamp operand only')},
        ),
        DriverEntry(
            'database.batch_pipeline_shadow.stale_jobs',
            domains={'namespace': namespaces},
            neutrals={'before': (7200.0, 'cutoff operand only; single-field bounded query')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_shadow.ShadowStore._busy',
            covered_by=('database.batch_pipeline_shadow.pool_busy',),
            reason='thin adapter forwards the owning client and stage-qualified namespace unchanged',
            expect_observed=False,
            body_digest='bf2a9290745e8dd01ebb927b03ed67b08fac05fdb43fd76f81f2dcfa54e0b85a',
        ),
        CoveredByEntry(
            'database.batch_pipeline_shadow.ShadowStore.reap',
            covered_by=('database.batch_pipeline_shadow.stale_jobs',),
            reason='bounded orchestration delegates its only query to stale_jobs; finish uses document transactions',
            expect_observed=False,
            body_digest='014a779e64fb2ab2baded6c4baef3ae9528bd080b8b7bafbd0e68948e8c418d4',
        ),
        CoveredByEntry(
            'database.batch_ramp.ramp_admission_policy',
            covered_by=('database.batch_ramp.read_owner_load',),
            reason='admission wrapper delegates both metadata queries to the owner-load reader; '
            'the intake-outcome evidence kwarg adds no query',
            expect_observed=False,
            body_digest='2d702e87308e65426820bbe9b4b89f492a966a01bc056fa39d63ed3a8545d649',
        ),
        DriverEntry(
            'database.batch_ramp.read_owner_load',
            base={'uid': 'synthetic-owner'},
            domains={'stage': ['prod', 'dev']},
            neutrals={
                'now': (100000.0, 'timestamp operand only'),
                'incoming_audio_seconds': (0, 'pure aggregation only'),
            },
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.ready_predecessor',
            covered_by=('database.batch_pipeline_store.ready_predecessor',),
            reason='thin adapter forwards the transaction-bound predecessor query unchanged',
            expect_observed=False,
            body_digest='345662386754d78758580d321467fcd012838fc0a9ae8194eeb7b3e6ede54f14',
        ),
        DriverEntry(
            'database.batch_pipeline_store.ready_predecessor',
            base={'owner_key': 'owner-hash', 'segment_id': 'segment-head'},
            domains={'namespace': namespaces, 'priority': [0, 1, 2, 3]},
            neutrals={'transaction': (None, 'transaction binding only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.reseed_hinted_activation',
            covered_by=('database.batch_pipeline_store.service_frontier',),
            reason='post-commit re-seed: the frontier query unchanged (no transaction) plus one direct control doc get',
            expect_observed=False,
            body_digest='291e5da2d4c6e71efd0228df175a5d33f4be713de834027c0aaa74d309678532',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.run',
            covered_by=('database.batch_pipeline_store.service_frontier',),
            reason='sync snapshot reuse and post-commit audit only touch point reads; frontier re-seed query unchanged',
            expect_observed=False,
            body_digest='12dc65dee72347d7c9343e193af6545451f98aec16478c8d8ebe6095c70892d8',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.service_frontier',
            covered_by=('database.batch_pipeline_store.service_frontier',),
            reason='thin adapter forwards the frontier query unchanged; lever admission_frontier_hint (default on) drops only the transaction binding',
            expect_observed=False,
            body_digest='7d17aaf2cfd2ce50e440465819226c1ada909b330a7d3842aab311bb59072b65',
        ),
        CoveredByEntry(
            'database.batch_pipeline_staging.reap',
            covered_by=('database.batch_pipeline_staging._due_page',),
            reason='guarded scan (SCA-7909) pages the sole query through _due_page; rows run in transactions',
            expect_observed=False,
            body_digest='9bf12bc7afe521dca1a19badb0a717d7d8e8d2c805d9ecec929a330b8fa00c82',
        ),
        DriverEntry(
            'database.batch_pipeline_staging._due_page',
            domains={'namespace': namespaces, 'after': [None, (datetime(2026, 10, 14, tzinfo=timezone.utc), 'cursor')]},
            neutrals={
                'before': (datetime(2026, 10, 15, tzinfo=timezone.utc), 'timestamp operand only'),
                'limit': (100, 'bounded page size only'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_staging.unsettled',
            domains={'namespace': namespaces, 'after': [None, (datetime(2026, 10, 14, tzinfo=timezone.utc), 'cursor')]},
            neutrals={
                'before': (datetime(2026, 10, 15, tzinfo=timezone.utc), 'timestamp operand only'),
                'limit': (100, 'bounded page size only'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.recovery_candidates',
            domains={
                'namespace': namespaces,
                'owner_id': ['synthetic-owner', None],
                'after_id': [None, 'held-09'],
            },
            neutrals={'limit': (10, 'bounded page size')},
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.fresh_recovery_candidates',
            domains={'namespace': namespaces, 'after': [None, {'at': 1.0, 'id': 'held-09'}]},
            profiles=(
                CallerProfile('fresh', {'catchup': [False], 'before': [None], 'recovery_state': ['held']}),
                CallerProfile('catchup', {'catchup': [True], 'before': [None], 'recovery_state': ['held']}),
                CallerProfile('parking', {'catchup': [False], 'before': [10.0], 'recovery_state': ['failed_held']}),
            ),
            neutrals={
                'since': (1.0, 'quarantine-time lower bound operand only'),
                'limit': (10, 'bounded page size'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.parked_empty_asr_candidates',
            domains={
                'namespace': namespaces,
                'after_id': [None, 'held-09'],
            },
            neutrals={'limit': (64, 'bounded page size')},
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.parked_language_candidates',
            domains={
                'namespace': namespaces,
                'owner_id': ['synthetic-owner', None],
                'after_id': [None, 'held-09'],
            },
            neutrals={'limit': (8, 'bounded page size')},
        ),
        DriverEntry(
            'utils.batch_pipeline.parked_sweep.parked_page',
            domains={'namespace': namespaces, 'expired': [False, True], 'after': [None, 'held-09']},
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.dead_held_candidates',
            domains={'namespace': namespaces, 'after_id': [None, 'held-09']},
            neutrals={'limit': (32, 'bounded page size')},
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.held_expired_stock',
            domains={'namespace': namespaces},
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.held_candidates',
            domains={'namespace': namespaces, 'after_id': [None, 'held-09']},
            neutrals={'limit': (32, 'bounded page size')},
        ),
        DriverEntry(
            'database.batch_pipeline_quarantine_recovery.input_expiring_candidates',
            domains={
                'namespace': namespaces,
                'after': [
                    None,
                    {
                        'enqueued_at': {'at': 1.0, 'id': 'held-09'},
                        'audio_staged_at': {'at': 1.0, 'id': 'held-10'},
                    },
                ],
            },
            neutrals={'now': (3000000.0, 'expiry cutoff operand only')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.projection_page',
            domains={
                'namespace': namespaces,
                'after': [None, (2.0, 'result-100'), (2.0, 3.0, 'result-100')],
                'states': [
                    ('pending', 'persisted', 'ready'),
                    ('pending',),
                    ('persisted', 'ready'),
                    ('pending', 'persisted', 'ready', 'quarantine_held'),
                ],
                'exclude_async': [False, True],
            },
            profiles=(
                CallerProfile('legacy', {'due_before': [None], 'followup_due_before': [None]}),
                CallerProfile('finish_clock', {'due_before': [3000000.0], 'followup_due_before': [None]}),
                CallerProfile('followup_clock', {'due_before': [None], 'followup_due_before': [3000000.0]}),
            ),
            neutrals={
                'limit': (100, 'bounded page size only'),
                'include_outbox': (False, 'reports a subset of the existing page without changing query shape'),
                'snapshots': ({}, 'collects already returned snapshots without changing query shape'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_projection_followup_clock.random_open_commit',
            domains={'namespace': namespaces},
            patchers=(_fixed_random_row,),
        ),
        DriverEntry(
            'database.batch_pipeline_store.projection_outbox_page',
            domains={'namespace': namespaces, 'due_after': [None, 2999700.0]},
            neutrals={'now': (3000000.0, 'due cutoff operand only'), 'limit': (100, 'bounded page size only')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.projection_successor',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces, 'previous': [None, 'segment-head']},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.projection_successor',
            covered_by=('database.batch_pipeline_store.projection_successor',),
            reason='store adapter forwards namespace, owner and predecessor unchanged',
            expect_observed=False,
            body_digest='96adabf372104327c5a8065ef2ff06621648ee242b3415d04b047d50ded9e6b1',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.projection_pending',
            covered_by=('database.batch_pipeline_store.projection_page',),
            reason='legacy first-page adapter discards the cursor and forwards the snapshot output',
            expect_observed=False,
            body_digest='f29f4cb63365f045480c42e81c86a59f7f4aef335442835039d801b6e58fe7de',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.projection_page',
            covered_by=('database.batch_pipeline_store.projection_page',),
            reason='store adapter forwards namespace, limit, cursor, drain states, clocks and snapshot output',
            expect_observed=False,
            # Re-reviewed for the scoped dual-clock composition: both clock cutoffs and
            # async exclusion are forwarded unchanged to the recorded projection_page driver.
            # Clock-order exclusivity and finish-only exclusion stay in the query builder.
            body_digest='8d8e799134cfbd6471a820d0a4eb6fdf76162f6c8b93457756a1496aeec45e7d',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.projection_page_with_outbox',
            covered_by=('database.batch_pipeline_store.projection_page',),
            reason='requests coverage metadata on the same legacy page and forwards query scope unchanged',
            expect_observed=False,
            body_digest='f13299101963feeb96452b98bd9efa5df4d171133ecbf8179ea00ef2fee69140',
        ),
        CoveredByEntry(
            'database.batch_pipeline_projection_outbox.due_query',
            covered_by=('database.batch_pipeline_store.projection_outbox_page',),
            reason='builds the bounded due query consumed by the page driver under both due-time ranges',
            expect_observed=False,
            body_digest='093cc4ed40804c3a6ba19cfa4daf25e98d3751b0205abad00eecf9bd35a06917',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.projection_outbox_page',
            covered_by=('database.batch_pipeline_store.projection_outbox_page',),
            reason='store adapter forwards namespace, inclusive upper due time, exclusive optional lower due time and page size',
            expect_observed=False,
            body_digest='939b87e8f80f0643f1c90384f175b04e65e97a8f33c9c86d92d5500b572ef091',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.projection_pending',
            covered_by=('database.batch_pipeline_store.projection_page',),
            reason='thin store adapter forwards namespace, bounded page size and snapshot output',
            expect_observed=False,
            body_digest='4f0082bd3a8c3ca62b45d3695d6459a60a9ebe22f076ac95d42867d22ad9f761',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.first_pending',
            covered_by=('database.batch_pipeline_store.first_pending',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='48a4a9544add4433487df790e5884203eec835b9f8b16ed977c4743b88b596ea',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.due',
            covered_by=('database.batch_pipeline_store.due',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='6082abc15cee6736e23fa3554fbaa74ce65f751082a884e67416eda0757bc5ea',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.due_records',
            covered_by=('database.batch_pipeline_store.due_records',),
            reason='promotes parked recoveries through the guarded scan, then delegates its arguments to the named query builder',
            expect_observed=False,
            body_digest='7e2e2ce79eb79b8b81b18de6231d08abc3cc871a43d6ef2a107f2bfeebf289e0',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.oldest',
            covered_by=('database.batch_pipeline_store.oldest',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='ce672d79f4c8c453f5096d0ff9a6a074277caff55c0ae5cb80900698125f0327',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.control_candidate',
            covered_by=('database.batch_pipeline_store.control_candidate',),
            reason='thin store adapter forwards namespace and bounded query arguments unchanged',
            expect_observed=False,
            body_digest='d82ee8b1c03be61b104e25304d6a0a732a9b59453fd302f4e7794a75622d65ad',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.oldest_retry',
            covered_by=('database.batch_pipeline_store.oldest_retry',),
            reason='thin store adapter forwards namespace and bounded query arguments unchanged',
            expect_observed=False,
            body_digest='8d77904364b37100b5816f0252831ef6cf8807930dba8671cdc56bf603340315',
        ),
        DriverEntry(
            'database.batch_pipeline_store.service_frontier',
            domains={'namespace': namespaces, 'priority': [0, 1, 2, 3]},
            neutrals={'transaction': (None, 'transaction binding only'), 'timeout': (None, 'RPC deadline only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.control_candidates',
            covered_by=('database.batch_pipeline_store.control_candidates',),
            reason='thin store adapter forwards namespace and bounded query arguments unchanged',
            expect_observed=False,
            body_digest='c1ce9e8170a7fde0e6a82c44a2db0c0c18909cba723e9cefd402cfe1f7993df9',
        ),
        DriverEntry(
            'database.batch_pipeline_store.control_candidates',
            domains={
                'namespace': namespaces,
                'priority': [0, 1, 2, 3],
                'pool': ['batch', 'live'],
                'worker_id': ['', 'worker-a'],
                'fanout': [None, 16, 64],
            },
            neutrals={'now': (1.0, 'eligibility timestamp operand only')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.control_candidate',
            domains={
                'namespace': namespaces,
                'priority': [0, 1, 2, 3],
                'pool': ['batch', 'live'],
                'worker_id': ['', 'worker-a'],
            },
            neutrals={
                'now': (1.0, 'eligibility timestamp operand only'),
                'exclude': ((), 'in-memory exclusion only'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_store.oldest_retry',
            domains={'namespace': namespaces, 'priority': [0, 1, 2, 3]},
        ),
        DriverEntry(
            'database.batch_pipeline_store.timeliness_sample',
            domains={
                'namespace': namespaces,
                'terminal_empty_processed': [False, True],
            },
            neutrals={
                'epoch': (1.0, 'cohort boundary operand only'),
                'now': (10000.0, 'SLA cutoff operand only; due > epoch drives the new-breach counts'),
                'sla': (7200.0, 'SLA width operand only'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_store.timeliness_all_time_counts',
            domains={'namespace': namespaces},
        ),
        DriverEntry(
            'database.batch_pipeline_store.first_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces},
            neutrals={'transaction': (None, 'transaction binding only, no shape change')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.pending_page',
            covered_by=('database.batch_pipeline_store.pending_page',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='3db149e26c3623c3c53e21d91df9cd241926dc225f270e7cfb417be615a4ce00',
        ),
        DriverEntry(
            'database.batch_pipeline_store.pending_page',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces, 'after': [None, (0.0, 'synthetic-cursor')]},
            neutrals={
                'limit': (160, 'bounded pending prefix or continuation'),
                'transaction': (None, 'transaction binding only, no shape change'),
            },
        ),
        DriverEntry(
            'database.batch_pipeline_store.recent_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces},
            neutrals={
                'since': (2900000.0, 'capture window operand only; the range sits on the first ordered field'),
                'limit': (160, 'bounded page only'),
                'timeout': (None, 'read deadline only, no shape change'),
            },
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.first_ready_pending',
            covered_by=('database.batch_pipeline_store.first_ready_pending',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='9999bc14a1c88206f5d98e34284f7895c179c73ab563bf813b179faa417076ba',
        ),
        DriverEntry(
            'database.batch_pipeline_store.first_ready_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces},
            neutrals={'transaction': (None, 'transaction binding only, no shape change')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.ready_pending',
            covered_by=('database.batch_pipeline_store.ready_pending',),
            reason='thin adapter for the existing ready-head shape; only the bounded page cap differs',
            expect_observed=False,
            body_digest='48c1a206ba4e768ab07b48cd7c79df4e759cbe32c576c5723abba4d9b874d18a',
        ),
        DriverEntry(
            'database.batch_pipeline_store.ready_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces, 'after': [None, (0.0, 'synthetic-cursor')]},
            neutrals={'limit': (160, 'bounded exceptional sibling-group page only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.longest_ready_pending',
            covered_by=('database.batch_pipeline_store.longest_ready_pending',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='c36f3f2504728cdf4473b0443f0371b3c15e124eb1a2f740fab411eee14f6337',
        ),
        DriverEntry(
            'database.batch_pipeline_store.longest_ready_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.fresh_pending',
            covered_by=('database.batch_pipeline_store.fresh_pending',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='d9b3d9c6a869efec2ed3ff0379930dbe43de3cadc01bba28c96051986be058c2',
        ),
        DriverEntry(
            'database.batch_pipeline_store.fresh_first_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces, 'ready': [False, True], 'after': [None, (0.0, 'synthetic-cursor')]},
            neutrals={'transaction': (None, 'transaction binding only, no shape change')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.fresh_first_pending',
            covered_by=('database.batch_pipeline_store.fresh_first_pending',),
            reason='thin transactional adapter selects the ready equality without changing query ordering',
            expect_observed=False,
            body_digest='4f39ccf9ae86a51ead9d6d4c43ce46f2455c10ce999918cf293fd142b0c3756c',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreTransaction.fresh_first_ready_pending',
            covered_by=('database.batch_pipeline_store.fresh_first_pending',),
            reason='thin transactional adapter selects the ready equality without changing query ordering',
            expect_observed=False,
            body_digest='bd2a5ddf5a4c4b1d0bbc6145621622530adb9b1a158c13f8f1691fa2786725ec',
        ),
        DriverEntry(
            'database.batch_pipeline_store.fresh_pending',
            base={'owner_key': 'owner-hash'},
            domains={'namespace': namespaces},
            neutrals={'limit': (8, 'bounded page size')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.ready_owners',
            domains={
                'namespace': namespaces,
                'after_owner_key': [None, 'synthetic-cursor'],
                'ceiling_owner_key': [None, 'synthetic-ceiling'],
                'descending': [False, True],
            },
            neutrals={'limit': (2, 'bounded owner count only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.ready_owners',
            covered_by=('database.batch_pipeline_store.ready_owners',),
            reason='thin store adapter forwards the owner cursor unchanged',
            expect_observed=False,
            body_digest='b5d53e56900da07d2069cd1068218cb1515895a8dfd35f91dab9d06390cd02cf',
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.held_merge_owners',
            covered_by=('database.batch_pipeline_store.held_merge_owners',),
            reason='thin store adapter delegates unchanged query arguments to the named query builder',
            expect_observed=False,
            body_digest='55ac8d67e8e3e3fb689c9e9e086084a6acbcd7f5bb3b0b3f6186f5014cafc143',
        ),
        DriverEntry(
            'database.batch_pipeline_store.held_merge_owners',
            domains={'namespace': namespaces, 'after': [None, 'owner-hash']},
            neutrals={'limit': (50, 'bounded page size')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.promote_record_recoveries',
            covered_by=('database.batch_pipeline_store.due_page',),
            reason='guarded promotion (SCA-7909) pages its waiting-state query through due_page; promotion uses document transactions',
            expect_observed=False,
            body_digest='6ee33d7de94284779c1779f46bc38025c11c25c45de70ed1e1a7b0bcafcdb02d',
        ),
        DriverEntry(
            'database.batch_pipeline_store.due_page',
            domains={
                'namespace': namespaces,
                'state': ['leased', 'retry', 'record_recovery_waiting'],
                'after': [None, (1.0, 'synthetic-cursor')],
            },
            neutrals={'now': (1.0, 'timestamp operand only'), 'limit': (100, 'bounded page size only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_store.FirestoreStore.due_page',
            covered_by=('database.batch_pipeline_store.due_page',),
            reason='thin adapter forwards the client, namespace, state, cutoff, page bound and page cursor',
            expect_observed=False,
            body_digest='9062788cf933f10d83e1782a608f90c7b65c9cceb9232b3d9cbbb238879fba83',
        ),
        DriverEntry(
            'database.batch_pipeline_store.due',
            domains={
                'namespace': namespaces,
                'state': ['leased', 'retry', 'result_ready', 'record_pending', 'record_recovery_waiting'],
                'limit': [1, 100, 500, 999],
                'promote_recoveries': [False, True],
            },
            neutrals={'now': (1.0, 'timestamp operand only')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.due_records',
            domains={'namespace': namespaces, 'limit': [1, 100, 500, 999], 'above': [None, 0]},
            neutrals={'now': (1.0, 'timestamp operand only')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.oldest',
            domains={'namespace': namespaces, 'priority': [0, 1, 2, 3], 'ready_only': [False, True]},
        ),
        DriverEntry(
            'database.batch_pipeline_projection_release.expired_page_ids',
            domains={'namespace': namespaces, 'after_id': [None, 'result-100']},
            neutrals={'limit': (32, 'bounded page size only; equality single-field index')},
        ),
        DriverEntry(
            'database.batch_pipeline_projection_release.held_page_ids',
            domains={'namespace': namespaces, 'after_id': [None, 'result-100']},
            neutrals={'limit': (128, 'bounded page size only; equality is served by the automatic single-field index')},
        ),
        DriverEntry(
            'database.batch_pipeline_projection_release.assignment_held_page_ids',
            domains={'namespace': namespaces, 'after_id': [None, 'job-100']},
            neutrals={'limit': (128, 'bounded page size only')},
        ),
        CoveredByEntry(
            'database.batch_pipeline_projection_release.release_page',
            covered_by=(
                'database.batch_pipeline_projection_release.held_page_ids',
                'database.batch_pipeline_projection_release.assignment_held_page_ids',
            ),
            reason='thin 2-tuple wrapper over release_page_settled; no queries of its own',
            expect_observed=False,
            body_digest='15ce4bf78a33ea401c5eeb56e895c088a75ffc45471d268784f7f174e6474f30',
        ),
        CoveredByEntry(
            'database.batch_pipeline_projection_release.release_page_settled',
            covered_by=(
                'database.batch_pipeline_projection_release.held_page_ids',
                'database.batch_pipeline_projection_release.assignment_held_page_ids',
            ),
            reason='bounded release scan delegates queries to both page builders; resets are document transactions',
            expect_observed=False,
            body_digest='d863e83874910f88595eb18925f58f8129e1665d7b14dbde81179c443a75c632',
        ),
        CoveredByEntry(
            'database.batch_pipeline_projection_release.release_scan_pass',
            covered_by=(
                'database.batch_pipeline_projection_release.held_page_ids',
                'database.batch_pipeline_projection_release.assignment_held_page_ids',
            ),
            reason='thin 2-tuple wrapper over release_scan_pass_settled; no queries of its own',
            expect_observed=False,
            body_digest='92308c42482933a9adde1ca3fc20dff803d3c7c3be88d134d608e532061a1d22',
        ),
        CoveredByEntry(
            'database.batch_pipeline_projection_release.release_scan_pass_settled',
            covered_by=(
                'database.batch_pipeline_projection_release.held_page_ids',
                'database.batch_pipeline_projection_release.assignment_held_page_ids',
            ),
            reason='two durable cursors share release_page_settled; cursor reads and writes are document operations',
            expect_observed=False,
            body_digest='0b064975a7115e66ee082bdf546b2b9bcfc75cbdf14bf08e67ccb595027c4de2',
        ),
    )

"""End-to-end unit tests for the global Dec 12 plugin holdback guard, outage alerts, CLI, and invisibility fence.

Covers:
- Global restricted store (`account_deletion_plugin_holdbacks`: `_manifest` + 16 hash-prefix shards):
  atomic write, read, full-store verification, atomic removal, and fail-closed rejection on every
  missing/corrupt/count-mismatch/checksum-mismatch condition.
- Scoped fail-closed account deletion across app delete, `erase_now=True`, Support wipe, and T+7
  re-wipe: accounts with zero creator apps are unaffected by a store outage; accounts with >=1
  creator app fail closed before any mutation, emit `event=account_deletion_plugin_holdback_unavailable`,
  mark `wipe_status='failed'` so they retry and surface in `scan_overdue_deletions()` (#30200).
- Missing-marker stop emits `event=account_deletion_plugin_holdback_unavailable reason=marker_missing`
  without fabricating a marker row.
- Union semantics when per-marker `preserve_plugin_app_ids` and global store disagree.
- Periodic <1h store health check in `account_deletion_recheck.run_monitoring_pass()`.
- Operator CLI (`seed`, `remove`, `verify`) dry-run vs `--apply` with zero raw IDs emitted.
- Post-deletion invisibility & unusability across apps, personas, reviews, API keys, OAuth,
  MCP OAuth callback, chat app tools, and conversation reprocess selection.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from fastapi import HTTPException
import pytest

from database import account_deletion_creator_apps
from database import account_deletion_recheck as recheck_db
from database import apps as apps_db
from database import persona_sources
from database import user_data_deletion
from database import webhook_health
from database.account_deletion_plugin_holdback import (
    PLUGIN_HOLDBACK_COLLECTION,
    PLUGIN_HOLDBACK_MANIFEST_DOC_ID,
    PLUGIN_HOLDBACK_SHARD_KEYS,
    PRESERVE_PLUGIN_APP_IDS_FIELD,
    PluginHoldbackMarkerMissingError,
    PluginHoldbackReadError,
    build_global_plugin_holdback_documents,
    compute_plugin_holdback_ids_sha256,
    plugin_holdback_shard_doc_id,
    plugin_holdback_shard_key,
    read_global_preserved_plugin_app_ids,
    remove_global_plugin_holdback_ids,
    resolve_preserved_plugin_app_ids_for_account,
    verify_global_plugin_holdback_store,
    write_global_plugin_holdback_store,
)
from routers import apps as apps_router
from routers import conversations as conversations_router
from scripts import account_deletion_plugin_holdback_store as holdback_cli
from services.users import account_deletion_recheck
from tests.unit.test_account_deletion_plugin_holdback import (
    _FakeFirestore,
    _delete_collection,
    _load_account_deletion_service,
)
from tests.unit.test_oauth_token_async_boundaries import _loaded_oauth_router
from utils import apps as apps_utils
from utils.retrieval.tools import app_tools

UID = 'uid-global-holdback-owner'
OTHER_UID = 'uid-other-viewer'


class _TransactionalFakeFirestore(_FakeFirestore):
    """Extends `_FakeFirestore` with a real Firestore-compatible transaction context."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_reads = False

    def get_all(self, refs, **kwargs):
        if self.fail_reads:
            raise RuntimeError('simulated firestore get_all outage')
        return super().get_all(refs, **kwargs)

    def transaction(self):
        return _FakeTransaction(self)


class _FakeTransaction:
    def __init__(self, store: _TransactionalFakeFirestore) -> None:
        self._store = store
        self._id = b'fake-tx'
        self._read_only = False
        self._max_attempts = 1
        self._writes: list[tuple[tuple[str, ...], dict[str, Any]]] = []

    def _begin(self, retry_id=None) -> None:
        self._writes = []

    def _rollback(self) -> None:
        self._writes = []

    def _commit(self) -> None:
        for path, payload in self._writes:
            self._store.docs[path] = json.loads(json.dumps(payload, default=str))
        self._writes = []

    def _clean_up(self) -> None:
        self._writes = []

    @property
    def in_progress(self) -> bool:
        return True

    def set(self, ref: Any, data: dict[str, Any], merge: bool = False) -> None:
        if merge and ref.path in self._store.docs:
            merged = dict(self._store.docs[ref.path])
            merged.update(data)
            self._writes.append((ref.path, merged))
        else:
            self._writes.append((ref.path, dict(data)))


def _seed_store(store: _FakeFirestore, record_ids: set[str] | frozenset[str]) -> None:
    manifest_doc, shard_docs = build_global_plugin_holdback_documents(record_ids)
    store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)] = manifest_doc
    for doc_id, payload in shard_docs.items():
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, doc_id)] = payload


def _patch_map(monkeypatch: pytest.MonkeyPatch, target: Any, attrs: dict[str, Any]) -> None:
    for name, value in attrs.items():
        monkeypatch.setattr(target, name, value)


# ---------------------------------------------------------------------------
# 1. Global store integrity: write / read / verify / remove / fail-closed
# ---------------------------------------------------------------------------


def test_global_store_write_verify_read_and_remove_round_trip():
    store = _TransactionalFakeFirestore()
    initial_ids = {f'rec-{i:04d}' for i in range(64)}
    written = write_global_plugin_holdback_store(initial_ids, firestore_client=store)
    assert written.total_count == 64
    assert written.ids_sha256 == compute_plugin_holdback_ids_sha256(initial_ids)
    assert sum(written.shard_counts.values()) == 64

    verified = verify_global_plugin_holdback_store(firestore_client=store)
    assert verified == written

    matched = read_global_preserved_plugin_app_ids(
        ['rec-0001', 'rec-0032', 'not-in-list'],
        firestore_client=store,
    )
    assert matched == frozenset({'rec-0001', 'rec-0032'})
    assert read_global_preserved_plugin_app_ids([], firestore_client=store) == frozenset()

    removed = remove_global_plugin_holdback_ids({'rec-0001', 'rec-0032', 'already-absent'}, firestore_client=store)
    assert removed.before_count == 64
    assert removed.removed_count == 2
    assert removed.not_found_count == 1
    assert removed.after_count == 62
    assert removed.ids_sha256 == compute_plugin_holdback_ids_sha256(initial_ids - {'rec-0001', 'rec-0032'})

    after_verify = verify_global_plugin_holdback_store(firestore_client=store)
    assert after_verify.total_count == 62
    assert after_verify.ids_sha256 == removed.ids_sha256
    assert read_global_preserved_plugin_app_ids(['rec-0001', 'rec-0002'], firestore_client=store) == frozenset(
        {'rec-0002'}
    )


def test_empty_seeded_store_passes_while_unseeded_missing_manifest_fails_closed():
    empty_store = _TransactionalFakeFirestore()
    with pytest.raises(PluginHoldbackReadError) as missing_exc:
        read_global_preserved_plugin_app_ids(['app-1'], firestore_client=empty_store)
    assert missing_exc.value.reason == 'manifest_missing'

    write_global_plugin_holdback_store(frozenset(), firestore_client=empty_store)
    verified = verify_global_plugin_holdback_store(firestore_client=empty_store)
    assert verified.total_count == 0
    assert read_global_preserved_plugin_app_ids(['app-1'], firestore_client=empty_store) == frozenset()


@pytest.mark.parametrize(
    ('tamper', 'expected_reason'),
    [
        ('drop_manifest', 'manifest_missing'),
        ('bad_manifest_schema', 'manifest_invalid'),
        ('manifest_missing_shard_key', 'manifest_invalid'),
        ('manifest_total_count_mismatch', 'count_mismatch'),
        ('manifest_global_checksum_mismatch', 'checksum_mismatch'),
        ('drop_shard', 'shard_missing'),
        ('shard_count_mismatch', 'count_mismatch'),
        ('shard_checksum_mismatch', 'checksum_mismatch'),
        ('shard_wrong_bucket_id', 'shard_invalid'),
        ('shard_duplicate_id', 'shard_invalid'),
        ('read_error', 'store_read_failed'),
    ],
)
def test_global_store_fails_closed_on_every_tamper_or_outage(tamper: str, expected_reason: str):
    store = _TransactionalFakeFirestore()
    _seed_store(store, {'app-alpha', 'app-beta', 'persona-gamma'})
    alpha_shard = plugin_holdback_shard_key('app-alpha')
    alpha_doc_id = plugin_holdback_shard_doc_id(alpha_shard)
    other_shard = next(k for k in PLUGIN_HOLDBACK_SHARD_KEYS if k != alpha_shard)
    other_doc_id = plugin_holdback_shard_doc_id(other_shard)

    if tamper == 'drop_manifest':
        del store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]
    elif tamper == 'bad_manifest_schema':
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]['schema_version'] = 99
    elif tamper == 'manifest_missing_shard_key':
        del store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]['shards']['f']
    elif tamper == 'manifest_total_count_mismatch':
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]['total_count'] = 999
    elif tamper == 'manifest_global_checksum_mismatch':
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]['ids_sha256'] = '0' * 64
    elif tamper == 'drop_shard':
        del store.docs[(PLUGIN_HOLDBACK_COLLECTION, alpha_doc_id)]
    elif tamper == 'shard_count_mismatch':
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, alpha_doc_id)]['record_ids'] = []
    elif tamper == 'shard_checksum_mismatch':
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, alpha_doc_id)]['sha256'] = 'f' * 64
    elif tamper == 'shard_wrong_bucket_id':
        # Move app-alpha into another shard with matching count & sha256 to prove bucket affinity check catches it.
        bad_ids = sorted(set(store.docs[(PLUGIN_HOLDBACK_COLLECTION, other_doc_id)]['record_ids']) | {'app-alpha'})
        bad_hash = compute_plugin_holdback_ids_sha256(bad_ids)
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, other_doc_id)]['record_ids'] = bad_ids
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, other_doc_id)]['count'] = len(bad_ids)
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, other_doc_id)]['sha256'] = bad_hash
        manifest = store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]
        manifest['shards'][other_shard] = {'count': len(bad_ids), 'sha256': bad_hash}
        manifest['total_count'] += 1
    elif tamper == 'shard_duplicate_id':
        dup_ids = ['app-alpha', 'app-alpha']
        dup_hash = compute_plugin_holdback_ids_sha256(dup_ids)
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, alpha_doc_id)]['record_ids'] = dup_ids
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, alpha_doc_id)]['count'] = 2
        store.docs[(PLUGIN_HOLDBACK_COLLECTION, alpha_doc_id)]['sha256'] = dup_hash
        manifest = store.docs[(PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID)]
        delta = 2 - manifest['shards'][alpha_shard]['count']
        manifest['shards'][alpha_shard] = {'count': 2, 'sha256': dup_hash}
        manifest['total_count'] += delta
    elif tamper == 'read_error':
        store.fail_reads = True

    with pytest.raises(PluginHoldbackReadError) as read_exc:
        read_global_preserved_plugin_app_ids(['app-alpha'], firestore_client=store)
    assert read_exc.value.reason == expected_reason

    with pytest.raises(PluginHoldbackReadError) as verify_exc:
        verify_global_plugin_holdback_store(firestore_client=store)
    assert verify_exc.value.reason == expected_reason


# ---------------------------------------------------------------------------
# 2. Scoped fail-closed wipe, union semantics, erase_now, overdue alert, & marker_missing alert
# ---------------------------------------------------------------------------


def test_scoped_fail_closed_allows_zero_app_account_during_store_outage_and_blocks_app_owner(caplog):
    # Store has NO global manifest (simulating outage).
    outage_store = _FakeFirestore()
    outage_store.docs[('account_deletions', UID)] = {
        'wipe_status': 'pending',
        'wipe_intent_at': datetime.now(timezone.utc) - timedelta(days=25),
    }

    # Case A: account owns ZERO plugins_data docs -> succeeds despite global store outage.
    resolved_empty = resolve_preserved_plugin_app_ids_for_account(
        UID,
        app_client=outage_store,
        firestore_client=outage_store,
        require_marker=True,
        log_on_error=True,
    )
    assert resolved_empty == frozenset()

    # Case B: account owns >=1 plugins_data doc -> fails closed BEFORE wipe, logs alert, marks failed, surfaces in #30200.
    outage_store.docs[('plugins_data', 'dec12-private-app-1')] = {
        'id': 'dec12-private-app-1',
        'uid': UID,
        'private': True,
    }
    service = _load_account_deletion_service(holdback_store=outage_store)
    service.users_db.mark_user_deletion_wipe_failed.side_effect = lambda u: outage_store.docs[
        ('account_deletions', u)
    ].update({'wipe_status': 'failed'})
    with caplog.at_level('ERROR', logger='database.account_deletion_plugin_holdback'):
        outcome = service.background_wipe_user_data(UID)

    assert outcome is False
    service.users_db.mark_user_deletion_wipe_running.assert_not_called()
    service.auth.delete_account.assert_not_called()
    service.users_db.delete_user_data.assert_not_called()
    service.users_db.mark_user_deletion_wipe_failed.assert_called_once_with(UID)
    holdback_logs = '\n'.join(
        r.getMessage() for r in caplog.records if r.name == 'database.account_deletion_plugin_holdback'
    )
    assert 'event=account_deletion_plugin_holdback_unavailable reason=manifest_missing source=wipe' in holdback_logs
    assert UID not in holdback_logs
    assert 'dec12-private-app-1' not in holdback_logs

    # Waiting failed deletion surfaces in #30200 stuck-deletion alert scan.
    overdue = recheck_db.scan_overdue_deletions(firestore_client=outage_store, now=datetime.now(timezone.utc))
    assert overdue.active == 1


def test_missing_marker_emits_alert_log_without_fabricating_marker(caplog):
    store = _FakeFirestore()
    _seed_store(store, {'dec12-private-app-1'})
    store.docs[('plugins_data', 'dec12-private-app-1')] = {'id': 'dec12-private-app-1', 'uid': UID, 'private': True}
    service = _load_account_deletion_service(holdback_store=store)
    with caplog.at_level('ERROR', logger='database.account_deletion_plugin_holdback'):
        outcome = service.background_wipe_user_data(UID)

    assert outcome is False
    service.users_db.mark_user_deletion_wipe_running.assert_not_called()
    service.users_db.mark_user_deletion_wipe_failed.assert_not_called()
    service.auth.delete_account.assert_not_called()
    assert ('account_deletions', UID) not in store.docs
    holdback_logs = '\n'.join(
        r.getMessage() for r in caplog.records if r.name == 'database.account_deletion_plugin_holdback'
    )
    assert 'event=account_deletion_plugin_holdback_unavailable reason=marker_missing source=wipe' in holdback_logs
    assert UID not in holdback_logs


def test_union_semantics_and_erase_now_preserve_exact_global_and_marker_records_only(monkeypatch):
    store = _TransactionalFakeFirestore()
    write_global_plugin_holdback_store({'dec12-global-app', 'dec12-global-persona'}, firestore_client=store)
    store.docs[('account_deletions', UID)] = {
        'wipe_status': 'pending_deletion',
        'wipe_requested_erase_now': True,
        PRESERVE_PLUGIN_APP_IDS_FIELD: ['marker-only-app'],
    }
    store.docs[('users', UID)] = {'email': 'owner@example.com'}
    store.docs[('users', UID, 'conversations', 'c1')] = {'title': 'erase me'}
    store.docs[('plugins_data', 'dec12-global-app')] = {'id': 'dec12-global-app', 'uid': UID, 'private': True}
    store.docs[('plugins_data', 'dec12-global-app', 'api_keys', 'k1')] = {'hashed': 'h1'}
    store.docs[('plugins_data', 'dec12-global-persona')] = {
        'id': 'dec12-global-persona',
        'uid': UID,
        'private': True,
        'capabilities': ['persona'],
    }
    store.docs[('plugins_data', 'marker-only-app')] = {'id': 'marker-only-app', 'uid': UID, 'private': True}
    store.docs[('plugins_data', 'post-dec12-app')] = {'id': 'post-dec12-app', 'uid': UID, 'private': True}
    store.docs[('plugins_data', 'post-dec12-app', 'api_keys', 'k2')] = {'hashed': 'h2'}

    # First verify background_wipe_user_data (invoked by app delete, erase_now=True, Support, and T+7 re-wipe)
    # computes the exact union before transitioning and forwards it to users_db.delete_user_data.
    service = _load_account_deletion_service(holdback_store=store)
    service.users_db.delete_user_data.return_value = {'status': 'ok'}
    assert service.background_wipe_user_data(UID) is True
    forwarded = service.users_db.delete_user_data.call_args.kwargs['preserved_plugin_app_ids']
    assert forwarded == frozenset({'dec12-global-app', 'dec12-global-persona', 'marker-only-app'})

    # Now execute purge_user_subtree against the same store and verify exact survivors vs erasures.
    _patch_map(
        monkeypatch,
        user_data_deletion,
        {
            'account_authority_writer_enabled': lambda: False,
            'get_data_plane_firestore_client': lambda: store,
            'purge_plugin_user_state': lambda *_a: None,
            'purge_finalization_jobs': lambda *_a, **_kw: None,
            'purge_selfheal_pilot_rows': lambda *_a, **_kw: None,
            'purge_keyed_notes_attempts': lambda *_a, **_kw: None,
            'erase_owner_records': lambda *_a, **_kw: None,
            '_sweep_speaker_evidence': lambda *_a, **_kw: None,
            'delete_app_cache_by_id': MagicMock(),
            'delete_generic_cache': MagicMock(),
            'invalidate_public_approved_apps_cache': MagicMock(),
            'invalidate_popular_apps_cache_db': MagicMock(),
        },
    )
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _u: None)

    result = user_data_deletion.purge_user_subtree(
        UID,
        store,
        _delete_collection,
        preserved_plugin_app_ids=forwarded,
    )
    assert result['status'] == 'ok'
    # Global + marker union kept intact (including subcollections).
    assert ('plugins_data', 'dec12-global-app') in store.docs
    assert ('plugins_data', 'dec12-global-app', 'api_keys', 'k1') in store.docs
    assert ('plugins_data', 'dec12-global-persona') in store.docs
    assert ('plugins_data', 'marker-only-app') in store.docs
    # Unlisted app and all other user data erased.
    assert ('plugins_data', 'post-dec12-app') not in store.docs
    assert ('plugins_data', 'post-dec12-app', 'api_keys', 'k2') not in store.docs
    assert ('users', UID) not in store.docs
    assert ('users', UID, 'conversations', 'c1') not in store.docs

    # After Security removes `dec12-global-app` from the global store, a re-wipe erases it cleanly.
    remove_global_plugin_holdback_ids({'dec12-global-app'}, firestore_client=store)
    result2 = user_data_deletion.purge_user_subtree(
        UID,
        store,
        _delete_collection,
        preserved_plugin_app_ids=frozenset(),
    )
    assert result2['status'] == 'ok'
    assert ('plugins_data', 'dec12-global-app') not in store.docs
    assert ('plugins_data', 'dec12-global-app', 'api_keys', 'k1') not in store.docs
    assert ('plugins_data', 'dec12-global-persona') in store.docs
    assert ('plugins_data', 'marker-only-app') in store.docs


def test_erase_now_router_dispatches_to_start_account_deletion(monkeypatch):
    from routers import account_deletion as deletion_router

    captured: dict[str, Any] = {}

    def fake_start(uid, *, reason=None, reason_details=None, grace=False, erase_now=False):
        captured.update({'uid': uid, 'grace': grace, 'erase_now': erase_now})
        return {'status': 'ok', 'message': 'queued', 'pending_deletion': False, 'wipe_at': None}

    _patch_map(
        monkeypatch,
        deletion_router,
        {
            'start_account_deletion': fake_start,
            'auth': SimpleNamespace(enforce_account_deletion_http_access=lambda _u, **_kw: None),
        },
    )
    resp = deletion_router.delete_account(
        request=deletion_router.DeleteAccountRequest(erase_now=True),
        grace=True,
        uid=UID,
    )
    assert resp['status'] == 'ok'
    assert captured == {'uid': UID, 'grace': True, 'erase_now': True}


# ---------------------------------------------------------------------------
# 3. Periodic <1h store health monitor in account_deletion_recheck
# ---------------------------------------------------------------------------


def test_periodic_monitor_reports_store_outage_within_one_hour(caplog):
    broken_store = _FakeFirestore()  # missing _manifest
    with caplog.at_level('ERROR', logger='database.account_deletion_plugin_holdback'):
        ok = account_deletion_recheck.report_plugin_holdback_store_health(firestore_client=broken_store)
    assert ok is False
    assert 'event=account_deletion_plugin_holdback_unavailable reason=manifest_missing source=monitor' in caplog.text

    healthy_store = _TransactionalFakeFirestore()
    write_global_plugin_holdback_store({'rec-1', 'rec-2'}, firestore_client=healthy_store)
    assert account_deletion_recheck.report_plugin_holdback_store_health(firestore_client=healthy_store) is True


# ---------------------------------------------------------------------------
# 4. Operator CLI: seed (JSONL & plain), remove, verify — dry-run default & zero ID leakage
# ---------------------------------------------------------------------------


def test_operator_cli_seed_verify_and_remove_never_prints_record_ids(tmp_path: Path, capsys):
    store = _TransactionalFakeFirestore()
    jsonl_path = tmp_path / 'dec12.jsonl'
    rows = [
        json.dumps({'record_id': 'secret-rec-001', 'owner_id': 'u1', 'kind': 'app', 'has_login': True, 'group': 'g'}),
        json.dumps(
            {'record_id': 'secret-rec-002', 'owner_id': 'u2', 'kind': 'persona', 'has_login': False, 'group': 'g'}
        ),
        json.dumps({'record_id': 'secret-rec-003', 'owner_id': None, 'kind': 'app', 'has_login': None, 'group': 'g'}),
    ]
    jsonl_path.write_text('\n'.join(rows) + '\n', encoding='utf-8')
    file_sha = hashlib.sha256(jsonl_path.read_bytes()).hexdigest()

    # Dry-run seed validates without mutating store.
    assert (
        holdback_cli.main(
            ['seed', '--input', str(jsonl_path), '--expected-count', '3', '--expected-file-sha256', file_sha],
            firestore_client=store,
        )
        == 0
    )
    dry_out = capsys.readouterr().out
    assert json.loads(dry_out)['applied'] is False
    assert (PLUGIN_HOLDBACK_COLLECTION, PLUGIN_HOLDBACK_MANIFEST_DOC_ID) not in store.docs
    assert 'secret-rec-' not in dry_out

    # Apply seed writes and verifies atomically.
    assert (
        holdback_cli.main(
            [
                'seed',
                '--input',
                str(jsonl_path),
                '--expected-count',
                '3',
                '--expected-file-sha256',
                file_sha,
                '--apply',
            ],
            firestore_client=store,
        )
        == 0
    )
    apply_out = capsys.readouterr().out
    apply_summary = json.loads(apply_out)
    assert apply_summary['applied'] is True
    assert apply_summary['verified_total_count'] == 3
    assert 'secret-rec-' not in apply_out

    # Verify succeeds.
    assert holdback_cli.main(['verify'], firestore_client=store) == 0
    verify_out = capsys.readouterr().out
    assert json.loads(verify_out)['total_count'] == 3
    assert 'secret-rec-' not in verify_out

    # Dry-run remove reports projected aggregate counts without mutating store or echoing IDs.
    remove_file = tmp_path / 'remove.txt'
    remove_file.write_text('secret-rec-002\nmissing-rec-999\n', encoding='utf-8')
    assert (
        holdback_cli.main(
            ['remove', '--ids-file', str(remove_file), '--expected-remove-count', '2'],
            firestore_client=store,
        )
        == 0
    )
    remove_dry_out = capsys.readouterr().out
    remove_dry = json.loads(remove_dry_out)
    assert remove_dry['applied'] is False
    assert remove_dry['would_remove_count'] == 1
    assert remove_dry['would_not_found_count'] == 1
    assert remove_dry['projected_after_count'] == 2
    assert 'secret-rec-' not in remove_dry_out
    assert 'missing-rec-' not in remove_dry_out

    # Remove 1 ID via plain-text file (apply).
    remove_file.write_text('secret-rec-002\n', encoding='utf-8')
    assert (
        holdback_cli.main(
            ['remove', '--ids-file', str(remove_file), '--expected-remove-count', '1', '--apply'],
            firestore_client=store,
        )
        == 0
    )
    remove_out = capsys.readouterr().out
    remove_summary = json.loads(remove_out)
    assert remove_summary['removed_count'] == 1
    assert remove_summary['verified_total_count'] == 2
    assert 'secret-rec-' not in remove_out


# ---------------------------------------------------------------------------
# 5. Post-deletion invisibility & unusability across ALL hardened product surfaces
# ---------------------------------------------------------------------------


def test_kept_record_is_invisible_and_unusable_across_product_surfaces(monkeypatch):
    deleted_app = {
        'id': 'kept-app-1',
        'uid': UID,
        'name': 'Kept Private App',
        'description': 'secret',
        'category': 'other',
        'capabilities': ['chat', 'external_integration'],
        'private': True,
        'approved': False,
        'disabled': False,
        'external_integration': {
            'app_home_url': 'https://example.com',
            'mcp_server_url': 'https://mcp.example.com',
            'mcp_oauth_tokens': {'client_id': 'c', 'redirect_uri': 'https://cb', 'token_endpoint': 'https://tok'},
        },
        'chat_tools': [
            {
                'name': 'secret_tool',
                'description': 'secret tool',
                'endpoint': 'https://example.com/tool',
            }
        ],
    }
    deleted_persona = {
        'id': 'kept-persona-1',
        'uid': UID,
        'name': 'Deleted User Persona',
        'username': 'deletedhandle',
        'persona_prompt': 'CONFIDENTIAL PROMPT',
        'private': True,
        'approved': False,
        'capabilities': ['persona'],
        'category': 'personality-emulation',
    }
    no_owner_private = {
        'id': 'no-owner-1',
        'uid': None,
        'name': 'Legacy No-Owner Private',
        'private': True,
        'approved': False,
        'capabilities': ['chat'],
    }

    _patch_map(
        monkeypatch,
        apps_utils,
        {
            'account_deletion_blocks_user_work': lambda u: u == UID,
            'is_tester': lambda _u: True,
            'get_app_cache_by_id': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_app_by_id_db': lambda aid: {
                'kept-app-1': deleted_app,
                'no-owner-1': no_owner_private,
            }.get(aid),
            'get_api_key_by_hash_db': lambda aid, _h: {'id': 'k1'} if aid == 'kept-app-1' else None,
            'get_persona_by_uid_db': lambda u: deleted_persona if u == UID else None,
        },
    )

    # 1) get_available_app_by_id: hidden from everyone (including testers, unauthenticated, and former owner).
    assert apps_utils.get_available_app_by_id('kept-app-1', OTHER_UID) is None
    assert apps_utils.get_available_app_by_id('kept-app-1', UID) is None
    assert apps_utils.get_available_app_by_id('kept-app-1', None) is None
    # No-owner private record is NOT exposed to unauthenticated uid=None (closes None == None bug).
    assert apps_utils.get_available_app_by_id('no-owner-1', None) is None

    # 2) verify_api_key: rejects valid API key of a deleted creator's kept app (covers integration.py + notifications.py).
    assert apps_utils.verify_api_key('kept-app-1', 'sk_valid_secret_key') is False
    # Also fails closed when deletion authority raises.
    monkeypatch.setattr(
        apps_utils,
        'account_deletion_blocks_user_work',
        lambda _u: (_ for _ in ()).throw(RuntimeError('authority down')),
    )
    assert apps_utils.verify_api_key('kept-app-1', 'sk_valid_secret_key') is False
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda u: u == UID)

    # 3) get_persona_by_uid returns None for deleted creator.
    assert apps_utils.get_persona_by_uid(UID) is None

    # 4) routers/apps.py: app_reviews, twitter initial-message, twitter profile, mcp_oauth_callback.
    async def _passthrough(_exec, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def _fake_twitter_profile(_h: str):
        return SimpleNamespace(
            name='n', profile='h', rest_id='1', avatar='a', desc='d', friends=0, sub_count=0, id='1', status='ok'
        )

    prompt_called = MagicMock(return_value='leaked')
    _patch_map(
        monkeypatch,
        apps_router,
        {
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_app_reviews': lambda _aid: {'u1': {'uid': 'u1', 'score': 5, 'review': 'should not show'}},
            'get_persona_by_username_db': lambda _u: deleted_persona,
            'require_generated_compute': lambda *_a: None,
            'generate_persona_intro_message': prompt_called,
            'run_blocking': _passthrough,
            'consume_mcp_oauth_state': lambda _s: ('kept-app-1', UID),
            'get_twitter_profile': _fake_twitter_profile,
            'get_user_persona_by_uid': lambda _u: None,
            'get_persona_by_twitter_handle_db': lambda _h: deleted_persona,
        },
    )
    assert apps_router.app_reviews('kept-app-1') == []
    assert apps_router.get_twitter_initial_message('deletedhandle', uid=OTHER_UID) == {'message': ''}
    prompt_called.assert_not_called()
    profile_resp = asyncio.run(apps_router.get_twitter_profile_data('deletedhandle', uid=OTHER_UID))
    assert profile_resp.get('persona_id') is None
    assert profile_resp.get('persona_username') is None

    cb_resp = asyncio.run(apps_router.mcp_oauth_callback(code='c', state='s'))
    assert cb_resp.status_code == 404

    # 5) load_app_tools skips kept app whose creator is deletion-blocked.
    _patch_map(
        monkeypatch,
        app_tools,
        {
            'get_enabled_apps': lambda _u: ['kept-app-1'],
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'account_deletion_blocks_user_work': lambda u: u == UID,
        },
    )
    assert app_tools.load_app_tools(OTHER_UID) == []

    # 6) _validate_reprocess_app_selection returns 404 (not 403 oracle) for kept app of deleted creator.
    with pytest.raises(HTTPException) as reprocess_exc:
        _patch_map(
            monkeypatch,
            __import__('database.apps', fromlist=['get_app_by_id_db']),
            {'get_app_by_id_db': lambda _a: deleted_app},
        )
        conversations_router._validate_reprocess_app_selection(OTHER_UID, 'kept-app-1')
    assert reprocess_exc.value.status_code == 404

    # 7) routers/oauth.py: oauth_authorize and oauth_token return 404 for kept app of deleted creator.
    with _loaded_oauth_router() as (oauth_mod, _fb, _apps_db):
        oauth_mod.get_app_by_id_db = lambda _aid: deleted_app
        oauth_mod.is_app_creator_deletion_blocked = lambda app: app.get('uid') == UID
        with pytest.raises(HTTPException) as auth_exc:
            oauth_mod.oauth_authorize(MagicMock(), app_id='kept-app-1')
        assert auth_exc.value.status_code == 404
        with pytest.raises(HTTPException) as tok_exc:
            asyncio.run(
                oauth_mod.oauth_token(
                    firebase_id_token='tok',
                    app_id='kept-app-1',
                    state=None,
                    csrf_token='csrf',
                    oauth_csrf_cookie='csrf',
                )
            )
        assert tok_exc.value.status_code == 404


def test_split_plane_client_admin_routes_audio_bytes_username_and_bg_writers_honor_deletion_fence(monkeypatch, caplog):
    # 1) Split-plane parity: creator_owned_apps_firestore_client resolves data plane when authority writer enabled.
    data_plane_sentinel = object()
    compute_plane_sentinel = object()
    _patch_map(
        monkeypatch,
        account_deletion_creator_apps,
        {
            'account_authority_writer_enabled': lambda: True,
            'get_data_plane_firestore_client': lambda: data_plane_sentinel,
            'get_firestore_client': lambda: compute_plane_sentinel,
        },
    )
    assert account_deletion_creator_apps.creator_owned_apps_firestore_client() is data_plane_sentinel
    monkeypatch.setattr(account_deletion_creator_apps, 'account_authority_writer_enabled', lambda: False)
    assert account_deletion_creator_apps.creator_owned_apps_firestore_client() is compute_plane_sentinel

    deleted_app = {'id': 'kept-app-1', 'uid': UID, 'name': 'Kept', 'private': False, 'approved': False}
    deleted_persona = {'id': 'kept-persona-1', 'uid': UID, 'name': 'Kept P', 'username': 'keptuser', 'private': True}
    active_app = {'id': 'active-app-1', 'uid': OTHER_UID, 'name': 'Active', 'private': False, 'approved': False}

    # 2) Admin/review/moderation + verify-ownership + mcp_oauth_callback (even for mismatched uid) return 404 / hide.
    async def _passthrough(_exec, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    delete_persona_db = MagicMock()
    set_popular_db = MagicMock()
    _patch_map(
        monkeypatch,
        apps_utils,
        {'account_deletion_blocks_user_work': lambda u: u == UID},
    )
    _patch_map(
        monkeypatch,
        apps_router,
        {
            'has_valid_admin_key': lambda _k: True,
            'get_unapproved_public_apps_db': lambda **_kw: [deleted_app, active_app],
            'get_app_by_id_db': lambda aid: deleted_app if aid == 'kept-app-1' else None,
            'get_persona_by_id_db': lambda pid: deleted_persona if pid == 'kept-persona-1' else None,
            'get_personas_by_username_db': lambda _u: [deleted_persona],
            'delete_persona_db': delete_persona_db,
            'set_app_popular_db': set_popular_db,
            'run_blocking': _passthrough,
            'get_user_from_uid': lambda _u: {'uid': OTHER_UID},
            'auth': SimpleNamespace(
                get_user=lambda _u: SimpleNamespace(provider_data=[SimpleNamespace(provider_id='google.com')])
            ),
            'consume_mcp_oauth_state': lambda _s: ('kept-app-1', OTHER_UID),
        },
    )
    # Transactional moderation fence lives in database/apps.py (no TOCTOU pre-read in router).
    mod_store = _TransactionalFakeFirestore()
    mod_store.docs[('account_deletions', UID)] = {'wipe_status': 'completed'}
    mod_store.docs[('plugins_data', 'kept-app-1')] = dict(deleted_app)
    _patch_map(monkeypatch, apps_db, {'get_firestore_client': lambda: mod_store})

    unapproved = apps_router.get_unapproved_public_apps(response=MagicMock(), secret_key='adm')
    assert [a['id'] for a in unapproved] == ['active-app-1']

    for call in (
        lambda: apps_router.set_app_popular('kept-app-1', value=True, secret_key='adm'),
        lambda: apps_router.approve_app('kept-app-1', UID, SimpleNamespace(method='POST'), secret_key='adm'),
        lambda: apps_router.reject_app('kept-app-1', UID, SimpleNamespace(method='POST'), secret_key='adm'),
        lambda: apps_router.delete_persona('kept-persona-1', secret_key='adm'),
        lambda: apps_router.get_personas('keptuser', secret_key='adm'),
    ):
        with pytest.raises(HTTPException) as exc_info:
            call()
        assert exc_info.value.status_code == 404
    delete_persona_db.assert_not_called()
    set_popular_db.assert_not_called()
    assert mod_store.docs[('plugins_data', 'kept-app-1')]['approved'] is False

    # verify-ownership returns 404 (not 403 oracle) for a kept persona of a deleted creator.
    with pytest.raises(HTTPException) as verify_exc:
        asyncio.run(
            apps_router.verify_twitter_ownership_tweet(
                username='other', handle='other', uid=OTHER_UID, persona_id='kept-persona-1'
            )
        )
    assert verify_exc.value.status_code == 404

    # mcp_oauth_callback returns 404 (not 403 oracle) even when caller uid != deleted owner.
    cb_resp = asyncio.run(apps_router.mcp_oauth_callback(code='c', state='s'))
    assert cb_resp.status_code == 404

    # 3) is_audio_bytes_app_enabled ignores deleted creator's kept audio_bytes app.
    monkeypatch.setattr(apps_utils, 'get_available_apps', lambda _u, enabled_only=False: [])
    assert apps_utils.is_audio_bytes_app_enabled(OTHER_UID) is False

    # 4) persona_username_owners_db + reclaimed persona lookups skip deleted creator's older preserved doc.
    fake_db = MagicMock()
    older_deleted_doc = SimpleNamespace(
        id='01OLD_DELETED',
        to_dict=lambda: {'uid': UID, 'username': 'keptuser', 'name': 'Deleted'},
    )
    newer_active_doc = SimpleNamespace(
        id='02NEW_ACTIVE',
        to_dict=lambda: {'uid': OTHER_UID, 'username': 'keptuser', 'name': 'Reclaimed'},
    )
    fake_db.collection.return_value.where.return_value.limit.return_value.get.return_value = [
        older_deleted_doc,
        newer_active_doc,
    ]
    _patch_map(
        monkeypatch,
        apps_db,
        {
            'db': fake_db,
            'account_deletion_blocks_user_work': lambda u, **_kw: u == UID,
        },
    )
    assert apps_db.persona_username_owners_db('keptuser') == {OTHER_UID}
    assert apps_db.get_persona_by_username_db('keptuser')['uid'] == OTHER_UID
    assert apps_db.get_persona_by_twitter_handle_db('keptuser')['id'] == '02NEW_ACTIVE'
    assert apps_db.get_persona_by_username_twitter_handle_db('keptuser', 'keptuser')['id'] == '02NEW_ACTIVE'

    # 5) Split-plane write fence: when client is a real firestore.Client on a compute plane different from
    #    account_deletion_firestore_client(), is_creator_deletion_blocked_for_write checks the data plane fresh.
    from google.cloud import firestore as gcp_firestore

    class _FakeComputeClient(gcp_firestore.Client):
        def __init__(self) -> None:
            pass

    data_plane_marker_client = _FakeFirestore()
    _patch_map(
        monkeypatch,
        apps_db,
        {
            'account_deletion_firestore_client': lambda: data_plane_marker_client,
            'account_deletion_blocks_user_work': lambda u, *, firestore_client=None, fresh=False: (
                u == UID and firestore_client is data_plane_marker_client and fresh is True
            ),
        },
    )
    assert apps_db.is_creator_deletion_blocked_for_write(UID, client=_FakeComputeClient()) is True
    assert apps_db.is_creator_deletion_blocked_for_write(OTHER_UID, client=_FakeComputeClient()) is False

    # 6) Background writers refuse to mutate preserved evidence docs once creator deletion marker exists
    #    and never log raw app_id or uid.
    store = _TransactionalFakeFirestore()
    store.docs[('account_deletions', UID)] = {'wipe_status': 'completed'}
    store.docs[('plugins_data', 'kept-persona-1')] = {
        'id': 'kept-persona-1',
        'uid': UID,
        'description': 'original',
        'capabilities': ['persona'],
    }
    store.docs[('plugins_data', 'kept-app-1')] = {
        'id': 'kept-app-1',
        'uid': UID,
        'external_integration': {'mcp_oauth_tokens': {'refresh_token': 'r1'}},
    }
    monkeypatch.setattr(persona_sources, 'get_firestore_client', lambda: store)
    assert persona_sources._save('kept-persona-1', UID, lambda _c: {'description': 'mutated'}) is None
    assert store.docs[('plugins_data', 'kept-persona-1')]['description'] == 'original'

    committed, tokens = apps_db.commit_mcp_oauth_token_refresh(
        'kept-app-1',
        expected_refresh_token='r1',
        refreshed_tokens={'access_token': 'new', 'refresh_token': 'r2'},
        expected_uid=UID,
        firestore_client=store,
    )
    assert (committed, tokens) == (False, None)
    assert (
        store.docs[('plugins_data', 'kept-app-1')]['external_integration']['mcp_oauth_tokens']['refresh_token'] == 'r1'
    )

    app_ref = MagicMock()
    app_ref.get.return_value = SimpleNamespace(exists=True, to_dict=lambda: {'uid': UID})
    wh_db = MagicMock()
    wh_db.collection.return_value.document.return_value = app_ref
    _patch_map(
        monkeypatch,
        webhook_health,
        {
            'db': wh_db,
            'account_deletion_blocks_user_work': lambda u: u == UID,
        },
    )
    with caplog.at_level('INFO', logger='database.webhook_health'):
        webhook_health.disable_app_in_firestore('kept-app-1', 'timeout', 72)
    app_ref.update.assert_not_called()
    wh_logs = '\n'.join(r.getMessage() for r in caplog.records if r.name == 'database.webhook_health')
    assert 'owner_hash=' in wh_logs
    assert 'kept-app-1' not in wh_logs
    assert UID not in wh_logs

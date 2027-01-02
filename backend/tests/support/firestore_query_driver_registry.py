"""Explicit driver registry for every statically discovered ``database.*`` querying function.

Each entry is either a ``DriverEntry`` (driven across the full product of its
shape-affecting parameter domains), a ``CoveredByEntry`` (query shapes are
exercised by named drivers — private helpers and thin wrappers), or a
``SkipEntry`` (reasoned non-driven candidate). Entries are never generated at
test time: a newly discovered function has no entry until one is added here.
"""

from __future__ import annotations

import importlib
import os
import unittest.mock
from itertools import cycle

from config.rollout_cohorts import legacy_membership
from config.selfheal_pilot import PILOT_ID
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from types import SimpleNamespace
from typing import Any

from tests.support.firestore_query_drivers import (
    CLIENT,
    FROZEN_LATER,
    FROZEN_NOW,
    FROZEN_TODAY,
    SHAPE_UID,
    ref_query,
    CallerProfile,
    CoveredByEntry,
    DriverEntry,
    SkipEntry,
    noop,
    noop_true,
    ref_collection,
    ref_document,
    ref_transaction,
)
from tests.support.firestore_conversation_profiles import (
    COUNT_PROFILES,
    PHOTO_PROFILES,
    RECIPE_PROFILES,
    SCAN_PROFILES,
    WITHOUT_PHOTOS_PROFILES,
)
from tests.support.firestore_review_query_drivers import registry_extension as outside_drivers
from tests.support.firestore_dream_query_drivers import registry_extension as dream_drivers
from tests.support.firestore_usage_units_driver import DRIVER as USAGE_UNITS_DRIVER
from tests.support.firestore_batch_pipeline_drivers import entries as batch_pipeline_entries
from tests.support.firestore_allowance_hold_drivers import entries as allowance_hold_entries
from tests.support.firestore_batch_privacy_drivers import entries as batch_privacy_entries
from tests.support.firestore_home_feed_drivers import entries as home_feed_entries
from tests.support.firestore_composer_default_context_drivers import entries as composer_default_context_entries
from tests.support.firestore_memory_ledger_drivers import registry_extension as memory_ledger_drivers
from tests.support.firestore_lifecycle_metrics_drivers import entries as lifecycle_metrics_entries
from tests.support.firestore_task_filter_drivers import entries as task_filter_entries
from tests.support.firestore_conversations_v3_drivers import entries as conversations_v3_entries
from models.candidate import CandidateStatus
from models.chat_first import ChatFirstSubject
from models.frame_request import FrameRequestState
from models.goal import GoalRelationshipDisposition, GoalStatus
from models.task_recommendation import (
    FeedbackSubjectKind,
    NormalizedContextSnapshot,
    OpenLoopSnapshot,
    OutcomeCreate,
    TaskIntelligenceOutcomeCode,
    WhatMattersNowProjection,
)
from utils.memory.index_window_cursor import (
    encode_cursor as encode_memory_window_cursor,
    query_scope as memory_window_scope,
)
from database import merged_sources
from database.folders import FirestoreFolders
from database.action_items import FirestoreActionItems
from database.goals import FirestoreGoals
from database.workstreams import FirestoreWorkstreams
from dataclasses import replace
import fakeredis
from database.people import FirestorePeople
from database.ports.folders import FolderCreate
from database.ports.people import PersonDraft
from database.memories import MemoryListIndexState
from database.funded_usage_session import LegacyUsageSession
from database.memory_outbox_worker import (
    CanonicalMemoryOutboxSideEffects,
    CanonicalMemoryOutboxWorkerConfig,
    ExactCandidate,
)
from utils.other.list_budget import ListReadBudget
from database.memory_vector_repair_outbox_worker import VectorRepairOutboxWorkerTickConfig

UID = SHAPE_UID
T0 = FROZEN_NOW
T1 = FROZEN_LATER
D0 = FROZEN_TODAY

_LIMIT = (50, 'page bound; fixed small positive, not filter-affecting')
_LIMIT_OPT = (None, 'optional page bound; absent does not change filters')
_OFFSET = (0, 'row window; fixed, not filter-affecting')
_PAGE = (25, 'scan/page bound; fixed small positive, not filter-affecting')
_BUDGET = (None, 'request budget; RPC timeout/charge only, no filter effect')
_CURSOR = (None, 'opaque continuation token; absent keeps the offset contract')
_PAGE_ENVELOPE = (False, 'response envelope flag; no filter or order effect')
_CURSOR_PAGE = (None, 'caller-owned next_cursor sink; no filter or order effect')
_EXTRA_FIELDS = (('provenance',), 'widens the select projection only; no filter or order effect')
_DAYS = (30, 'window length; fixed, not filter-affecting')
_NOW = (None, 'defaults to frozen clock; none/set produce identical filters')
_NOOP = (noop, 'callback side-effect neutralized; does not affect filters')


def _seed(path: str, data: dict):
    def apply(client, combo, trial):
        client.documents[path] = dict(data)

    return apply


def _seed_folder_move(client, combo, trial):
    for cid in ('conv-1', 'conv-2'):
        client.documents[f'users/{UID}/conversations/{cid}'] = {'id': cid, 'discarded': False, 'folder_id': None}
    client.documents[f'users/{UID}/folders/folder-1'] = {'id': 'folder-1', 'name': 'Folder'}


def _queue_conversation_scan_pages(client, combo, trial):
    """One full batch page then an empty one, forcing a ``start_after`` cursor."""
    snapshot = client.snapshot(
        f'users/{UID}/conversations/conv-1',
        {'id': 'conv-1', 'created_at': T0, 'discarded': False, 'data_protection_level': 'standard'},
    )
    client.queue_results([snapshot])
    client.queue_results([])


def _queue_conversation_scan_page(client, combo, trial):
    """One short page: the recipe batches (50/100) end the scan without a cursor."""
    snapshot = client.snapshot(
        f'users/{UID}/conversations/conv-1',
        {'id': 'conv-1', 'created_at': T0, 'discarded': False, 'data_protection_level': 'standard'},
    )
    client.queue_results([snapshot])


def _seed_selfheal_pilot_candidates(client, combo, trial):
    """Seed the one-time pilot state and one synthetic manifest row."""
    pilot_path = f'selfheal_pilot_runs/{PILOT_ID}'
    client.documents[pilot_path] = {'status': 'prepared', 'active_generation': 1}
    client.documents[f'{pilot_path}/rows/row-1'] = {
        'generation': 1,
        'path': f'users/{UID}/conversations/conv-1',
        'uid': UID,
        'conversation_id': 'conv-1',
        'sort_clock': T0,
    }


def _redis_noop(dotted: str):
    """Return a patcher stubbing a bound redis helper with a callable returning ``None``."""

    def patcher(client):
        module_name, attr = dotted.rsplit('.', 1)
        module = importlib.import_module(module_name)
        return unittest.mock.patch.object(module, attr, lambda *a, **k: None)

    return patcher


def _memory_cache_passthrough(dotted: str):
    """Return a patcher replacing a ``get_memory_cache`` binding with one that always fetches."""
    cache = SimpleNamespace(get_or_fetch=lambda _key, fetch, ttl=None: fetch(), delete=lambda _key: None)

    def patcher(client):
        module_name, attr = dotted.rsplit('.', 1)
        module = importlib.import_module(module_name)
        return unittest.mock.patch.object(module, attr, lambda: cache)

    return patcher


def _stub(dotted: str, result: Any):
    """Return a patcher replacing ``dotted`` with a callable returning ``result``."""

    def patcher(client):
        module_name, attr = dotted.rsplit('.', 1)
        module = importlib.import_module(module_name)
        return unittest.mock.patch.object(module, attr, lambda *a, **k: result)

    return patcher


_CACHE_MISS = SimpleNamespace(mode='MISS', data=None)
_DEV_KEY = 'omi_dev_' + 'a' * 32
_MCP_KEY = 'omi_mcp_' + 'a' * 32

# Payload-only helpers have no query driver. Pin their reviewed bodies separately.
RECEIPT_PAYLOAD_BODY_DIGESTS = {
    'database.batch_pipeline_staging.retire_upload_reservation': '57a0e902dd6be3e218eb1a6aa77bccbb31fe78a9c8b02eb81127b93c96b26348',
}

BODY_DIGEST = {
    'database.chat.unlink_session_files': '4ca2186bfefb386a94951157d61b334a6dbbf00bf0894a88e406c9af95bd7808',
    'database.action_item_refresh._membership': 'dec819c81c4d33403d2e63a699665a52d2f56d6df793b8b7ad05984279820fc0',
    'database.sync_capture_clock._anchor_probe': '7c792e031505a86736b52aabb9e918326e269fd11d48d0a77e4981f5f3415108',
    'database.conversation_batch_purge_jobs.owner_batch': 'bda70df9bc1a88e5f02ef92e8c43da2cf56bb2f6431b894e9a433595c6a063c9',
    'database.owner_data_registry.erase_owner_records': '236b524eee37c20f0dab0a00f18f2f6e58e0df7440ae94b53e1c40e9c02e8436',
    'database.owner_data_registry.remaining_owner_records': '88c6af0deefda572203ffe1ad5920abab2c1c8df0b7f9ec317835dbbb8eefa36',
    'database.owner_data_registry._matches': '3ff5277de568e3053ef38906ed48eeed7aed2b3a916173eadd647d7315c9ffac',
    'database.record_pushd_inventory.marked_conversations': 'd68bf7d9b962eaa98138a2c3ad4b95949d05314c527241e4ab12ba1f528687b4',
    'database.conversation_list_bookmarks._fill_in_snapshot': '50c842c5c69dc854070988d475e5af4cb7d6100829734092abbe80c760bba507',
    'database.conversation_list_bookmarks.fill_offset_page': 'e8f4e9b6dcd29a2ebbf7a649cc21e9a0a94627ccedbba230142ad911295ad20e',
    'database.conversation_list_bookmarks._shadow': '3edea4cca2261ba22b920920281c3b29b0944c46e2a1d29a2ab76786b5a331ae',
    'database.conversation_list_bookmarks.count_through': '9667645dbf5a01419eed9784db7d0a22e69667a6b039510d7ea8368d2de66f0b',
    'database.conversation_list_bookmarks.ids_through': 'f23e99920370f1283dce079c0f50cc04e2f1dea3913e3cc0eac9efc40d4c9d08',
    'database.recurring_voice_privacy._resume': 'ca26bc4bf706eb8e09c990ab240aadecf4d8af451da252d491bcfad3fff8066c',
    'database.conversations.get_home_hybrid_conversations': '6a068ec56496143a7dd756f9ac30f5708590ac16cbf30fbe90496c604d3cc9e3',
    'database.home_visibility_index._certify': '7f785d2bdb22f2cf0ab4f7cc8b01da1ede8c0506c65205f1d83fed33648ddc0d',
    'llm_gateway.gateway.idempotency._request_body': '821d003b89db821c83bd02ba648b9f4a0fba5081d9e450a7cac38192b6382abd',
    'database.deletion_requests.marked_uids': 'a036016114963cd1826bbc79fe06c2b8b053e9f0c1f568d5a6102c6fded4b581',
    'database.legal_holds.list_legal_holds': 'adb83d85cbbabaa98a4d435147d92e2139b4e483c19a9c09e695c5f7fa4c517b',
    'utils.support.early_recordings._marked': 'f4ed0b1c017a12a636a780627850228ab9e0f5a30889930655287508fa131182',
    'utils.support.early_recordings._opened': 'd5f04afa48815508ac5265fb346f3de79d5addc9a1be4def648cf1287ece50b7',
    'utils.support.early_recordings._rows': '0a14dd8a7eeb816d21b3de9d2e29170f3a90e3c36e181fa2527e75f82fdd86b8',
    'utils.support.waiting_recordings._marked': '0b3290e6fb676907184f3d3323614eb1eb25e337765a06cb12fd6c68c7a9ab9a',
    'utils.support.held_uploads._held_ledger_rows': '1288c3ab0c5cb26aebe0c23476e79e2dc7051817fbf3689a356ce6b09adb3a51',
    'utils.support.holds._events': '360ff57663deaf3c17c934276f219cce74f4a468dc28c8a1145623524625927e',
    'utils.support.holds._held_deferred_deletes': '612a521045553ef1b02d1eb81aac37a3c63a75c598ce5e99484c007c7c87e878',
    'utils.support.uploads._receipts': 'da1c50e02551d9b0e3564c16ff74195e295fc89fcc272254eee9127332b9b415',
    'utils.support.retention._select_conversations': 'f36920350f4e3a557e0e474e8801ae414c21ce67203e0627f7a39ba820243d16',
    'database.conversations_v3_live._recent_window_query': '6f2c323bfa8df890362c6bdc4796182a70e4c704376bcb4944358560b12edc75',
    'database.conversations_v3._oldest_pending': 'e2da208a3dcbae7d7c7c59335883b422e27dc71c9cfae51568883aa452bcfc57',
    'database.conversations_v3._pending_started_between': 'af14329acd9cc36912cc6202c2e3a3db8d90acd3cf1aa4633a03df6c5c292a77',
    'database.merged_sources._claim_one': '48e460936404f42ac6c091be223adc9c4751f753fb062e40ab31e6ab9ff04530',
    'database.merged_sources.recheck': '60b2d16683b758836fa5b50c3f2f4047a5cdf8fc293bd242c3f9459d79959c66',
    'database.merged_sources.claim': 'f06d37186368b34b923ce20a9b2ae8b682e22121d934f4742eef4293e4dbca31',
    'database.conversations_v3.record_blocked': 'd99325118b52cffd73a2165e1e8fb720e5df15bf26de631b07896ce02003177a',
    # Re-reviewed 2026-12-30 (SCA-11601): passes already-loaded observed.get(cid) to recording_facts.project for dedupe. Reads and partition limits are unchanged.
    'database.conversations_v3.commit_projection': '74eea187ebb7bd5376be8e17cb6c3fd2b90d93fb144eb828ffbfb6512fe3ec8b',
    'services.first_week_summary_closeout.durable_outcome_counts': '2d897eaed1ab4b371b208b10e3297bf4f02d7090f0c4f82aa97b25bf8c2d20a2',
    'database.batch_pipeline_conversation_purge_scans._claim': 'dd9e9c02dcb51e2ec4f2d29ef0bc5193ec2b9b23e02a27250894773035fd62e2',
    'database.delete_leftovers.publish_delete_leftovers': 'de5af8ef164efa350e6da577ca2f8bb72286260bb18e48a4fa1a5085ec1a0942',
    'database.batch_privacy_dead_letter_stock.publish_dead_letter_stock': '95836f087ba8b4a8087b7b15f85c14f4f370844024fa786fff25a0d761d90617',
    # Re-reviewed (SCA-7909): the execution pass takes rows from _execution_candidates, which pages
    # due_jobs past rows outside the reason restriction or owner share; census in late_sweep_backlog.
    # Re-reviewed (SCA-6348 dead heads): only the admission predicate and a mode flag changed; same queries.
    'database.batch_privacy_late_sweeps.reconcile_batch_privacy_late_sweeps': 'e409a46d2c87b654416585d5c629364e107c62fddb136d12343224254bc70be7',
    'database.batch_privacy_late_sweeps._execution_candidates': 'd778979194081f0610d32512d176d57491a2f126edb9c1383bc405cebb8e5aaa',
    'database.batch_privacy_late_sweeps._count': '1d0f2a0724be87826c3ced23fce12e569cf1a17c43ca51477bafd80dfd676d19',
    'database.batch_privacy_late_sweeps._publish_backlog': '1978babe750f3a00173df5669bac7734854d37074b40cc7028d0f3bf2d785241',
    'database.batch_pipeline_conversation_purge_scans.run_job': 'c8c4b99c1205b380259f79e63b74795be0b0cf43c0f5845e7161879d17f001ee',
    'database.batch_pipeline_store.FirestoreStore.protected_retries': 'b55d2960c94057cb8df9b9cdd2e7728b6af63728bc0a2cb6f5bd333efed443a2',
    'database.batch_pipeline_store.FirestoreTransaction.protected_ready': 'c722019b927498cd74c6d5c4d3e52506c4e1318ef5ae74da4ddd17af978ae564',
    'database.batch_census_export._filtered': '6bac588e6afae4b032a876bd6944c4e0a6ec9e5f6ef9a37a0a744ddc940cf4e7',
    'database.stuck_people.held_people': '79af2217221de381fb42669782a0aecb477041b82b09c8840ce9190b9795104c',
    'database.batch_census_export._scope': '239ed05dc6fef88f4ed8a88b870867f37623329cb96d8b1131278a52a3652dc8',
    'database.batch_pipeline_allowance_migration.candidates': '04c9beae56ec6091544a2ec69a8ba170032dbe3670697b704db2f88d513bc5cb',
    'database.conversation_batch_purge_jobs.RunProgress.pending_segments': '86b3d882fe3c575b3a540bb00d1845c941c5256d99848c4dc89917eb707ff3cc',
    'database.conversations._PageFill._run_lean': '2c7b3b263c68d88522bbeda8a13abd42338529cedd7deab74614a916b6ac60c6',
    'database.conversations.get_closest_fenced_conversation_to_timestamps': '11e1da68257e2f8aba2928086615a63e1f4cebcd77c0312aa83bc54f33e0753f',
    'database.conversations._unbound_candidate_id': '16ec60291c8e1d97894c21cc495a588196d584fe2f2c546bf3761269bcf91630',
    'database.conversations.assign_sync_conversation': 'b1b987be7b5238b9e8f3c7bfc391e678b5796ddf26ece2cd811663acc793c65e',
    'database.conversation_batch_purge_jobs.RunProgress.segments': '8abb8d7ed330ab91cc91af8b792809121c06605ff0180e0c90da4b66d6e3ef45',
    'database.conversation_batch_purge_jobs._drop_segment_records': '2db3123e6e11d177d434326668969249a7fd4e0aade9788d045056fbdefe8c9d',
    'database.conversation_batch_purge_jobs._owes_segments': '5945da3db3e539efafe6dbc95560280683ea863b77a8e7e720ee3c2902b59c68',
    'database.conversation_batch_purge_jobs.run_job': '63adb84bff749e1ad9e622145a9e0b109c1d150630b8a16f6270fa6afbcd66f5',
    'database.batch_pipeline_store.promote_record_recoveries': '6ee33d7de94284779c1779f46bc38025c11c25c45de70ed1e1a7b0bcafcdb02d',
    'database.record_custody_receipts.prune': 'a01ec56fc4132450ccd96a0eb11f59bfbdfdb8e7760e8c8d565f11ccd3af8e23',
    'database.action_items.FirestoreActionItems.iter_all': '1bc86d38c0b932c87e130090fde9d1105a6ca0df82c636b7dca0e2fd24c9d6d3',
    'database.action_items.FirestoreActionItems.list_ids': '3948d1bcd948a5e6a36d39aef7d4a69bf19562b5fab40edf1e6775aa1165f7d7',
    'database.goals.FirestoreGoals.get_all': '9c29c7df864273b95db4bcad94948043418ce4b29c740ab0732816e2d59564e7',
    'database.goals.FirestoreGoals.get_history': '943dac16f0900da17e7ac97774fc1ce8e391547c5c09b7f67bf499bc559652f4',
    'database.goals.FirestoreGoals.get_user_goal': 'ade696f6b61651574b6177d4295e948fc0af3ed8ab3f5e637b64bdc1d09ded47',
    'database.goals.FirestoreGoals.get_user_goals': 'cfe0cfb49323686103c695408daa23bb4dc9e9eaeb7bf5f96d8fe2e2299f36a7',
    'database.goals.FirestoreGoals.list_progress_events': '738a79316daca63bc0f7637220d1b4c0223cac5947a137dde915cf003c7803d6',
    'database.workstreams.FirestoreWorkstreams.get_goal_detail': 'db1486096f370fc90d5def6596d75e7912daf639ee8bf716ecfcb203c2cb2193',
    'database.workstreams.FirestoreWorkstreams.get_workstream_detail': '84681496fb0fb8a17431715637822dff386e3309ddc2993d2dfd8929a6ff4448',
    'database.workstreams.FirestoreWorkstreams.list_artifact_descriptors': '6ca431c0d01f80749b2cddc4a72268a1a787ebe0cd0c9eed76698a1acf1246c3',
    'database.workstreams.FirestoreWorkstreams.list_continuation_checkpoints': '71769c81931af304434e48b08253a5f9263109b30e5917b57b7ef369f109edbd',
    'database.workstreams.FirestoreWorkstreams.list_events': 'd132dde8f888f782bc3fbb3481d0bc53185a0c5363bb4d0054fbe6ba916a41db',
    'database.workstreams.FirestoreWorkstreams.list_for_goal': 'bd79c36663771be0de8291ef0e13a3b72f1c765a995427f3e56be3ebea1e66b3',
    'database.workstreams.FirestoreWorkstreams.list_open': 'd8ccef4a6a4fafbf57a4905c0b96e0640df502ef136d1d209b8af0c3176516dc',
    'database.lifecycle_metrics_queries._where': '51d3e38b20df6800101fbf671471d2538c487d9c702698c6a9ad221c43f89a79',
    'database.lifecycle_metrics_queries._count': '842149666a8cdcdf6ae04e8f3df54df19c94f7669a48f3662e5882c17ca13700',
    'database.batch_pipeline_store.FirestoreStore.ready_for_capacity': 'bc3e99b5cb4b5c16a5798c797c156c0a2c64161d5f5ae37b2466365ddb10e9fa',
    'database.batch_pipeline_store.FirestoreStore.oldest_admissible_ready': '293687cc6708d7ab2f673cb2984e6bb8cbfe581fa526db8c1040fd011dc00107',
    'database.batch_pipeline_store.FirestoreStore.aged_ready': '6abad08ce99a709aa262fa609c2c64274f92f2522a28585d3fb0dfab5633ebe4',
    'database.batch_pipeline_projection_release.release_page': '15ce4bf78a33ea401c5eeb56e895c088a75ffc45471d268784f7f174e6474f30',
    'database.batch_pipeline_projection_release.release_page_settled': 'd863e83874910f88595eb18925f58f8129e1665d7b14dbde81179c443a75c632',
    'database.batch_pipeline_projection_release.release_scan_pass': '92308c42482933a9adde1ca3fc20dff803d3c7c3be88d134d608e532061a1d22',
    'database.batch_pipeline_projection_release.release_scan_pass_settled': '0b064975a7115e66ee082bdf546b2b9bcfc75cbdf14bf08e67ccb595027c4de2',
    # Re-reviewed 2027-01-02: swapped @firestore.transactional to per-call @transactional; query body unchanged.
    'database.monthly_usage_totals._rebuild': '2392df8414c1eaeefb0bf4c0648857b41b5110c1f832ccfbff27888478b1aa54',
    # Re-reviewed 2026-11-01: intake-outcome evidence kwarg only; no query or read added.
    'database.batch_ramp.ramp_admission_policy': '2d702e87308e65426820bbe9b4b89f492a966a01bc056fa39d63ed3a8545d649',
    # Re-reviewed 2026-11-05: forward presentation visibility only; cursor/query/budget bounds unchanged.
    'database.batch_pipeline_store.FirestoreTransaction.ready_predecessor': '345662386754d78758580d321467fcd012838fc0a9ae8194eeb7b3e6ede54f14',
    # SCA-5636 forwards snapshots already read by the same page query.
    'database.batch_pipeline_store.projection_pending': 'f29f4cb63365f045480c42e81c86a59f7f4aef335442835039d801b6e58fe7de',
    'database.batch_pipeline_store.FirestoreStore.projection_page': '8d8e799134cfbd6471a820d0a4eb6fdf76162f6c8b93457756a1496aeec45e7d',
    'database.batch_pipeline_store.FirestoreStore.projection_page_with_outbox': 'f13299101963feeb96452b98bd9efa5df4d171133ecbf8179ea00ef2fee69140',
    'database.batch_pipeline_projection_outbox.due_query': '093cc4ed40804c3a6ba19cfa4daf25e98d3751b0205abad00eecf9bd35a06917',
    'database.batch_pipeline_store.FirestoreStore.projection_outbox_page': '939b87e8f80f0643f1c90384f175b04e65e97a8f33c9c86d92d5500b572ef091',
    'database.batch_pipeline_store.FirestoreStore.projection_successor': '96adabf372104327c5a8065ef2ff06621648ee242b3415d04b047d50ded9e6b1',
    'database.batch_pipeline_store.FirestoreTransaction.service_frontier': '7d17aaf2cfd2ce50e440465819226c1ada909b330a7d3842aab311bb59072b65',
    'database.batch_pipeline_store.reseed_hinted_activation': '291e5da2d4c6e71efd0228df175a5d33f4be713de834027c0aaa74d309678532',
    # SCA-3598: transaction-local point reads only. The frontier query and post-commit audit are unchanged.
    'database.batch_pipeline_store.FirestoreStore.run': '12dc65dee72347d7c9343e193af6545451f98aec16478c8d8ebe6095c70892d8',
    'database.batch_pipeline_store.FirestoreStore.control_candidates': 'c1ce9e8170a7fde0e6a82c44a2db0c0c18909cba723e9cefd402cfe1f7993df9',
    'database.batch_pipeline_store.FirestoreStore.control_candidate': 'd82ee8b1c03be61b104e25304d6a0a732a9b59453fd302f4e7794a75622d65ad',
    'database.batch_pipeline_store.FirestoreStore.oldest_retry': '8d77904364b37100b5816f0252831ef6cf8807930dba8671cdc56bf603340315',
    'database.batch_pipeline_staging.reap': '9bf12bc7afe521dca1a19badb0a717d7d8e8d2c805d9ecec929a330b8fa00c82',
    'database.batch_pipeline_store.FirestoreStore.projection_pending': '4f0082bd3a8c3ca62b45d3695d6459a60a9ebe22f076ac95d42867d22ad9f761',
    'database.batch_pipeline_store.FirestoreStore.oldest': 'ce672d79f4c8c453f5096d0ff9a6a074277caff55c0ae5cb80900698125f0327',
    'database.batch_pipeline_store.FirestoreStore.due': '6082abc15cee6736e23fa3554fbaa74ce65f751082a884e67416eda0757bc5ea',
    'database.batch_pipeline_store.FirestoreStore.due_records': '7e2e2ce79eb79b8b81b18de6231d08abc3cc871a43d6ef2a107f2bfeebf289e0',
    'database.batch_pipeline_store.FirestoreStore.due_page': '9062788cf933f10d83e1782a608f90c7b65c9cceb9232b3d9cbbb238879fba83',
    'database.batch_pipeline_store.FirestoreTransaction.first_pending': '48a4a9544add4433487df790e5884203eec835b9f8b16ed977c4743b88b596ea',
    'database.batch_pipeline_store.FirestoreTransaction.pending_page': '3db149e26c3623c3c53e21d91df9cd241926dc225f270e7cfb417be615a4ce00',
    'database.batch_pipeline_store.FirestoreTransaction.fresh_first_pending': '4f39ccf9ae86a51ead9d6d4c43ce46f2455c10ce999918cf293fd142b0c3756c',
    'database.batch_pipeline_store.FirestoreTransaction.fresh_first_ready_pending': 'bd2a5ddf5a4c4b1d0bbc6145621622530adb9b1a158c13f8f1691fa2786725ec',
    'database.batch_pipeline_store.FirestoreTransaction.first_ready_pending': '9999bc14a1c88206f5d98e34284f7895c179c73ab563bf813b179faa417076ba',
    'database.batch_pipeline_store.FirestoreStore.ready_pending': '48c1a206ba4e768ab07b48cd7c79df4e759cbe32c576c5723abba4d9b874d18a',
    'database.batch_pipeline_store.FirestoreStore.longest_ready_pending': 'c36f3f2504728cdf4473b0443f0371b3c15e124eb1a2f740fab411eee14f6337',
    'database.batch_pipeline_store.FirestoreStore.fresh_pending': 'd9b3d9c6a869efec2ed3ff0379930dbe43de3cadc01bba28c96051986be058c2',
    'database.batch_pipeline_store.FirestoreStore.ready_owners': 'b5d53e56900da07d2069cd1068218cb1515895a8dfd35f91dab9d06390cd02cf',
    'database.batch_pipeline_store.FirestoreStore.held_merge_owners': '55ac8d67e8e3e3fb689c9e9e086084a6acbcd7f5bb3b0b3f6186f5014cafc143',
    # Discovery schedules each unqueued eligible owner on the size-based cadence. Reads are unchanged.
    'database.dream_scheduler.discover': '75ed5ca88b62580c1c80b0ea7774afc89955538cbc36349c1f396e6f6d436193',
    'database.proactivity_producers.mentor_history_query': '716c4f332e0ff0cf6fda3bcea41f479ce3bb7eb2956c8bfe37c61e0baabbfdb3',
    'database.proactivity_producers.recent_mentor_query': 'dc28a1084121daa40a430764d1c638ec4fe090e66dff499e0bec152444035dee',
    'database.proactivity_producers.task_items_query': '9e98b929e35f9118cdb76076bb526e41a5383d94d0304f098d17a0a2a3bc3cb5',
    'database.proactivity.cohort_query': 'b14c1c6f3a2f47db38dd468da1bf6b51054d27e6418d813a614cc5b9e1a7a698',
    'database.proactivity.feed_query': '9426ea3253186857c638371d1bcebb7007b92a9430aaad1db5e49e96465ddb84',
    'database.action_items._apply_action_item_date_filters': 'b69dc9810414753e0b0715560b872121566b965f36bdefc5b91869587037336f',
    # Re-reviewed 2026-12-22: forwards preserve_missing_owner post-read default only; query shape unchanged.
    # Re-reviewed 2026-12-28: forwards extra_fields, which widens the select projection only; query shape unchanged.
    'database.action_items._harvest_legacy_docs': 'bd675660b1345dfba7fd8562342a91af774b1c7b303fa6cfd1192931a3baf28d',
    'database.action_items._probe_legacy_completion_rows': '57a375ed6e56cdd9c6156ef4cee5944dbfb089a2477844c5b9c52de9a3214a30',
    'database.apps._fetch_public_approved_apps': 'ecd8306970c51ad7b9fb25c42ba8f6abbef57ebf64c169fd7c164280ec936dd8',
    # Re-reviewed: quiet admission uses the shared speech clock; query/read shapes are unchanged.
    # Re-reviewed 2026-11-04: atomic blocked_byok_at metadata only; query ownership is unchanged.
    # Re-reviewed: the early user-finish admission judges the snapshot already held; no collection query
    # (cohort mode adds one cached point read of the owner's rollout_cohorts document).
    # Re-reviewed 2026-12-10: adds a Redis delete of the compressed app catalog; queries unchanged.
    # Re-reviewed 2026-12-11 (SCA-8468): purges plugin_user_state/{uid} by point delete; queries unchanged.
    # Re-reviewed 2026-12-19: invalidates popular-apps cache when deleted apps were popular; queries unchanged.
    'database.apps.claim_username': '23b91144245bac9e517825f4bc52b0b9ab94978b6fdd803d3ee5c9fc91deb81e',
    # Re-reviewed 2026-12-20: also sweeps self-heal pilot rows before finalization jobs and deletes app reviews/usernames on wipe.
    # Re-reviewed 2026-12-24: reads account_deletions/{uid} + global holdback point docs and delegates creator-owned app enumeration to account_deletion_creator_apps.creator_owned_apps.
    # Re-reviewed 2026-12-29. The second recording_facts pass uses the existing paged list_documents helper without filters.
    'database.user_data_deletion.purge_user_subtree': 'e21c54048e351da32a05ca564fa1e37bf55aa59f07325aa28ffd63bbf6aeaab7',
    'database.account_deletion_creator_apps.creator_owned_app_ids': 'e250be3610f95fafe7be6bcabc4c650ab65d51cf786a9d8732bbadcb6dfebefa',
    # Closed batch recovery checks the existing recording lease and stamps the close marker.
    'database.conversation_finalization_jobs._create_or_get_finalization_intent_txn': '70d8781c61173f0d0302e63b5db15cff051edffb61efcfca1bfe00a9dc35c3a3',
    'database.durable_queue_age._publish_queue_ages': '58e66cfc32f39bdc2e9b1e6c805d18599c1ff14be8dbcff68eadc23506656d9b',
    'database.firestore_query_types.FirestoreQuerySpec.build': '2c26a157a8e87be2bcfef668e3bd5cdc0a9c0d96e0b56bada98c30741c8be01a',
    # Re-reviewed: the post-commit task-list cache invalidation adds no query.
    'database.workstreams.FirestoreWorkstreams.import_links_documents': 'b8617ff18f7f89e8f9d0419e7fb30d4e3f6a3df98f49ba7aa138d318807482ea',
    'database.server_batch_audio._other_socket_bounds': 'ee2966dbe18dabb3f1f0f0ef4ece230a9a03a12077a376799be9caa114cdeda9',
    'database.server_batch_audio._stretch_is_free': 'dacbcf3b6d65526e71487b0825451346de1315b527ca5ee4afdb07fbe22afd07',
    'database.server_batch_audio.note_server_batch_audio': '72c28070bcb7d4fc6c4dcfb01fbe2c299dd96a7c7f851c4c9c78cc2ce1439f6e',
    # Re-reviewed: public size guard rename and correction-parent rejection add
    # no query. Post-commit quiet retirement adds document reads only; terminal
    # streams still belong to the two driven callees. Retained extraction
    # re-encryption on protection upgrade adds no query or document read.
    # Donor dedupe uses the decoded transaction snapshot; its cohort gate can
    # refresh a document read, while post-commit bridge logging adds no query.
    # Encoded-size preflight and the size backstop add no serving query; the
    # discarded-barrier scan is still covered by the same two driven callees.
    # Recorded-span recomputation is pure; barrier queries still run under the covered callees.
    # Re-reviewed 2026-11-06: C2 preload runner and deleted-blob refusals; serving query shapes unchanged.
    # Re-reviewed 2026-12-23: the saved-phone-audio refusal (SCA-9435) reads only the two rows already loaded.
    # Re-reviewed 2026-12-26: taking the quiet mark off reads only the survivor row already loaded.
    'database.smart_merge.absorb_conversation': '67aa67e6ac9c805260241374b7006f21cdb57c05e55d5af82a1d51292f248db7',
    'database.omi_flags.read_all': '58b65fc434cd3253a55aa54c6defc2a4cfc40dc33b565326b6c688eb8ed374d3',
    'database.omi_flags.read_audit': '12ee243338e5fc080b8e2f81223586837bb454f8d8e14d711f3805c74e258cfa',
    'database.client_telemetry.recent_owner_ids': '65fe8200d7ad9418b793ccb0fa53a172b2576a80bba644caa3b36cdb53b74510',
    'services.users.data_export_iterators.iter_user_child_collections': 'c133a6dde502864dbd469a117e3052f1e28230005133d49072040ae3af50f2d7',
    # Open-loop store: whole-subcollection stream by document id, filtered in Python.
    'database.open_loops.get_loops': 'f4d9bd449d4e45fbe81ce42d21c7f80d026dcb56369cf95cded23374b6828e2e',
    'database.memory_ledger._append_commit_transaction': 'a30c4549844f8f10865249fc2c4444476c92a4d901191c69d2bac89a657ee7a8',
    'database.memory_ledger._append_commit_with_builder_transaction': '56a25d5b0c29b9ba6b58ddc4fe5e5fe83a78b54cdf5964b92f3c54e83aef01a3',
    'database.memory_ledger._assert_legacy_commit_privacy_fences': '59596ea3da66dd82e55c7a08ad949ee894ba1a4fe7714f79ced320955ed22959',
    # Lane 12 A6 staging backfill: an operator Cloud Run job, never a serving path.
    'database.jobstore.backfill._pages': 'b4170ee77666433d35e0d46a3ea23eed96930160fca3b84b9ffb4810c321b94f',
    'database.jobstore.backfill.backfill': '4b979526157be71d49595ebc54f6c01eb5fd307279b245e07907a5dc86fe8ad8',
    'database.jobstore.backfill.backfill_table': '4ee7bc177237443422fcd2fbef51e7dde2d6841f20751b26fa6b943d39824343',
    # Reviewed 2026-11-15: bounded reconcile-page operator CLI, not a serving caller.
    'database.jobstore.reconcile._primary_keys': '47158c3d453cda1ca78ea73d191f342a72e677bb2012ac67ee0c172f4e673cc8',
    'database.jobstore.reconcile.process_page': '0a7c1c343f8a0397e152558629477f9d0127e9e10a73fa829c7863d7209a0eea',
    'database.pinecone_partition_state._outstanding_mutations_allow_account_purge': '2a17f53589d700ef0a2c3cbe98728d6eba906673993bc90c74c75fbc39c218f0',
    'database.pinecone_partition_state.outstanding_mutations_allow_account_purge': '9ba0665ebefe82a16aea9d03826c54d7791198ef7fc5ec037b714c0e51459b09',
}

# Retained application entry-point recipes. Their query bodies now belong to
# repository methods, so they are exercised by the port surface suite rather
# than misclassified as direct query owners in the AST/index registry.
PORT_CALLER_DRIVERS: dict[str, DriverEntry] = {}
_PORT_CALLERS = frozenset(
    {
        'database.folders.bulk_move_conversations_to_folder',
        'database.folders.create_folder',
        'database.folders.delete_folder',
        'database.folders.get_conversations_in_folder',
        'database.folders.get_folder_by_category_mapping',
        'database.folders.get_folders',
        'database.folders.initialize_system_folders',
        'database.folders.move_conversation_to_folder',
        'database.folders.update_folder_conversation_count',
        'database.people.get_or_create_person_by_name',
    }
)

DRIVERS: dict[str, DriverEntry] = {}
COVERED_BY: dict[str, CoveredByEntry] = {}
SKIPS: dict[str, SkipEntry] = {}


class _PortRepoArgument:
    """Bind a fresh repository only after run_driver installs its fake client.

    The driver's argument copier invokes this once per trial; no SDK client is
    constructed at registry import time, and no fake client is deep-copied.
    """

    def __init__(self, factory, *, transaction=False):
        self.factory = factory
        self.transaction = transaction

    def __deepcopy__(self, memo):
        repo = self.factory(UID)
        if self.transaction:
            repo.transaction = repo.client.transaction()
        return repo


_PORT_MOVED = {
    'database.action_items.create_action_item': 'database.action_items.FirestoreActionItems.create_document',
    'database.action_items.create_action_items_batch': 'database.action_items.FirestoreActionItems.create_documents',
    'database.action_items.update_action_item': 'database.action_items.FirestoreActionItems.update_document',
    'database.action_items.restore_channel_write': 'database.action_items.FirestoreActionItems.restore_channel_document',
    'database.action_items.batch_update_action_items': 'database.action_items.FirestoreActionItems.update_documents',
    'database.action_items.delete_action_item': 'database.action_items.FirestoreActionItems.delete_document',
    'database.action_items.delete_action_items_batch': 'database.action_items.FirestoreActionItems.delete_documents',
    'database.action_items.delete_action_items_for_conversation': 'database.action_items.FirestoreActionItems.delete_conversation_documents',
    'database.action_items.retire_action_items_for_conversation': 'database.action_items.FirestoreActionItems.retire_conversation_documents',
    'database.action_items.batch_set_sync_requested': 'database.action_items.FirestoreActionItems.request_sync_documents',
    'database.action_items.batch_sync_update_action_items': 'database.action_items.FirestoreActionItems.sync_update_documents',
    'database.goals.create_goal': 'database.goals.FirestoreGoals.create_document',
    'database.goals.create_goal_idempotent': 'database.goals.FirestoreGoals.create_idempotent_document',
    'database.goals.update_goal': 'database.goals.FirestoreGoals.update_document',
    'database.goals.focus_goal': 'database.goals.FirestoreGoals.focus_document',
    'database.goals.unfocus_goal': 'database.goals.FirestoreGoals.unfocus_document',
    'database.goals.transition_goal_lifecycle': 'database.goals.FirestoreGoals.transition_lifecycle_document',
    'database.goals._append_goal_progress_event': 'database.goals.FirestoreGoals.__append_goal_progress_event',
    'database.goals.update_goal_progress': 'database.goals.FirestoreGoals.update_progress_document',
    'database.goals.delete_goal': 'database.goals.FirestoreGoals.delete_document',
    'database.workstreams.update_workstream': 'database.workstreams.FirestoreWorkstreams.update_document',
    'database.workstreams.append_workstream_event': 'database.workstreams.FirestoreWorkstreams.append_event_document',
    'database.workstreams.create_artifact_descriptor': 'database.workstreams.FirestoreWorkstreams.create_artifact_document',
    'database.workstreams.transition_artifact_status': 'database.workstreams.FirestoreWorkstreams.transition_artifact_document',
    'database.workstreams.upsert_continuation_checkpoint': 'database.workstreams.FirestoreWorkstreams.upsert_checkpoint_document',
    'database.workstreams.resolve_workstream_candidate': 'database.workstreams.FirestoreWorkstreams.resolve_candidate_document',
    'database.workstreams.resolve_work_intent': 'database.workstreams.FirestoreWorkstreams.resolve_intent_document',
    'database.workstreams.import_task_goal_links': 'database.workstreams.FirestoreWorkstreams.import_links_documents',
}
_PORT_FACTORIES = {'action_items': FirestoreActionItems, 'goals': FirestoreGoals, 'workstreams': FirestoreWorkstreams}


def _task_ticket_redis(client):
    redis = fakeredis.FakeRedis()
    return unittest.mock.patch.object(importlib.import_module('database.action_item_versions'), '_redis', lambda: redis)


def _add(entry: DriverEntry | CoveredByEntry | SkipEntry) -> None:
    if isinstance(entry, DriverEntry) and entry.function in set(_PORT_MOVED) | {
        'database.action_items.unlock_all_action_items',
        'database.action_item_refresh.reconcile',
        'database.action_item_refresh.replace',
    }:
        entry = replace(entry, patchers=entry.patchers + (_task_ticket_redis,))
    old_key = entry.function
    if old_key in _PORT_MOVED:
        if isinstance(entry, DriverEntry):
            PORT_CALLER_DRIVERS[old_key] = entry
            domain = old_key.split('.')[1]
            base = {k: v for k, v in entry.base.items() if k != 'uid'}
            base['self'] = _PortRepoArgument(_PORT_FACTORIES[domain])
            entry = replace(entry, function=_PORT_MOVED[old_key], base=base)
        else:
            entry = replace(entry, function=_PORT_MOVED[old_key])
    if isinstance(entry, CoveredByEntry):
        entry = replace(entry, covered_by=tuple(_PORT_MOVED.get(k, k) for k in entry.covered_by))
    if isinstance(entry, DriverEntry) and entry.function in _PORT_CALLERS:
        if entry.function in PORT_CALLER_DRIVERS:
            raise ValueError(f'duplicate port caller recipe: {entry.function}')
        PORT_CALLER_DRIVERS[entry.function] = entry
        return
    if entry.function in DRIVERS or entry.function in COVERED_BY or entry.function in SKIPS:
        raise ValueError(f'duplicate registry entry: {entry.function}')
    if isinstance(entry, DriverEntry):
        DRIVERS[entry.function] = entry
    elif isinstance(entry, CoveredByEntry):
        COVERED_BY[entry.function] = entry
    else:
        SKIPS[entry.function] = entry


def _range_page(client, combo, trial):
    client.queue_results([client.snapshot(f'users/{UID}/conversations/{i}', {'started_at': T0}) for i in range(65)])
    client.queue_results([])
    client.queue_results([])


_add(
    DriverEntry(
        'database.generation_sources.clean_account',
        base={'uid': UID, 'client': CLIENT},
        neutrals={
            'budget': _BUDGET,
            'raise_on_unavailable': (False, 'error mode does not change Firestore query shapes'),
        },
    )
)
_add(
    CoveredByEntry(
        'database.generation_sources.sparse_sources',
        ('database.generation_sources.clean_account',),
        'Cache eligibility uses the same sparse source checks without retaining any IDs.',
    )
)
_add(
    DriverEntry(
        'database.generation_sources.flagged', base={'uid': UID, 'client': CLIENT}, domains={'tasks': [True, False]}
    )
)
_add(
    DriverEntry(
        'utils.conversations.recording_intervals.probe',
        base={'uid': UID, 'timeout': 2.0, 'client': CLIENT},
        domains={'field': ['deleted_spans', 'send_blocked_spans'], 'limit': [1, 65]},
        neutrals={'live': (True, 'A certified absence skips this same query')},
    )
)
_add(
    DriverEntry(
        'utils.conversations.recording_intervals.evidence',
        base={
            'uid': UID,
            'rows': [{'sync_content_revision': 1, 'started_at': T0, 'finished_at': T0}],
            'client': CLIENT,
        },
        neutrals={
            'budget': (None, 'Memory reads adjust projection and page limits with the same filters and ordering'),
            'cards': (False, 'Input selection only, same queries for recording references'),
            'search_cards': (False, 'Input selection only, same queries for recording references'),
            'isolate_windows': (False, 'Localize unreadable results after querying the same ranges'),
            'versions': (None, 'Builder records the selected query bounds and interval state'),
            'transaction': (None, 'Commit repeats the range queries or their bounded fallback'),
            'prefetched': (None, 'Reuses the same bounded cut probes when available'),
        },
        setup=_range_page,
    )
)


for _entry in task_filter_entries():
    _add(_entry)


_add(DriverEntry("utils.support.dsar_export._require_audio_clearance", base={"uid": UID, "sections": {}}))
_add(DriverEntry('database._client.get_users_uid'))
_add(
    DriverEntry(
        'database.cloud_admission_grace.read_funding',
        base={'uid': UID, 'include_credit': False},
        domains={'window': [None, (1700000000, 1700604800)]},
        setup=_seed(f'users/{UID}', {'plan': 'basic'}),
    )
)
_add(
    CoveredByEntry(
        'database.cloud_admission_grace.pendant_use_by',
        ('database.cloud_admission_grace.read_funding',),
        'Missing stamp exercises both bounded history probes.',
    )
)
_add(
    DriverEntry(
        'database.transcript_multipart.parts_for_removal',
        base={
            'transaction': ref_transaction(),
            'conversations': ref_collection(f'users/{UID}/conversations'),
            'rows': [('conv-1', {'transcript_parts_present': True})],
        },
        neutrals={'limit': _LIMIT},
    )
)

_add(DriverEntry('database.recording_purge_queries.receipts', base={'client': CLIENT, 'slot': 'approved'}))
_add(
    DriverEntry(
        'database.recording_purge_queries.pending',
        base={'client': CLIENT, 'limit': 1000, 'tx': ref_transaction()},
        domains={'cursor': [None, ref_document('users/u/conversations/c')]},
    )
)
_add(
    DriverEntry(
        'database.recording_purge_queries.dependencies',
        base={'client': CLIENT, 'tx': ref_transaction(), 'uid': UID, 'rid': 'recording'},
    )
)
_add(DriverEntry('database.audio_purge.reconcile', base={'storage_client': None, 'buckets': []}))
_add(
    CoveredByEntry(
        'database.audio_purge.due',
        ('database.audio_purge.reconcile',),
        'One bounded audio gate recovery page per erasure tick.',
    )
)

# Conversation batch-purge reconciler: one single-field ``due_at`` range, oldest first, over the
# purge obligations or the accepted-delete erasure obligations.
_add(
    DriverEntry(
        'database.conversation_batch_purge_jobs.due_jobs',
        neutrals={'now': _NOW, 'limit': _LIMIT},
        domains={
            'collection': [
                'conversation_batch_purge_jobs',
                'conversation_erasure_jobs',
                'conversation_partial_erasure_jobs',
                'session_audio_purge_jobs',
            ],
            'post_window': [False, True],
        },
    )
)
# Daily count of deletes that left the conversation: one collection-group ``deleted_at`` range.
_add(DriverEntry('database.delete_leftovers.count_leftovers', neutrals={'now': _NOW}))
_add(
    CoveredByEntry(
        'database.delete_leftovers.publish_delete_leftovers',
        ('database.delete_leftovers.count_leftovers',),
        'The Redis-admitted publisher delegates its only Firestore reads to the count.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.delete_leftovers.publish_delete_leftovers'],
    )
)
_add(
    DriverEntry(
        'database.conversation_batch_purge_jobs.owner_rows',
        base={'uid': 'uid-1'},
    )
)
# Delayed second pass: single-field reads only (an outcome, a live lease, the schedule, the time of the delete).
_add(DriverEntry('database.delayed_purge_queue.started_rows'))
_add(DriverEntry('database.delayed_purge_queue.leased_rows', base={'now': T0}))
_add(DriverEntry('database.delayed_purge_queue.due_count', base={'now': T0}))
_add(DriverEntry('database.delayed_purge_queue.future_start_count', base={'cutoff': T0}))
_add(DriverEntry('database.delayed_purge_queue.due_rows', base={'now': T0}, neutrals={'limit': _LIMIT}))


def _delayed_page_cursor(client, combo, trial):
    if combo.get('after') is not None:
        combo['after'] = client.snapshot('conversation_batch_purge_jobs/cursor-1', {'post_window_started_at': T0})


_add(
    DriverEntry(
        'database.delayed_purge_queue.oldest_rows',
        neutrals={'limit': _LIMIT},
        domains={'start': [None, T0], 'after': [None, True]},
        setup=_delayed_page_cursor,
    )
)
# Paid-release intents (F6): one single-field ``due_at`` range, oldest first.
_add(DriverEntry('database.free_history.get_app_versions', base={'uid': UID}))
_add(DriverEntry('database.free_history.has_note_before', base={'uid': UID, 'before': T0}))
_add(
    DriverEntry(
        'database.go_paid_release.due',
        neutrals={'now': (1_800_000_000.0, 'fixed epoch; only the due_at bound value changes'), 'limit': _LIMIT},
    )
)
# Conversation search-index retries: one single-field ``due_at`` range, oldest first.
_add(
    DriverEntry(
        'database.conversation_search_index_jobs.due',
        neutrals={'now': (1_800_000_000.0, 'fixed epoch; only the due_at bound value changes'), 'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.go_conversation_purge.reconcile',
        neutrals={'limit': _LIMIT, 'budget_seconds': (20, 'stops the pass between rows; the query is the same')},
        patchers=(
            _stub('database.go_conversation_purge.workerd_url', 'https://fixture.invalid'),
            lambda client: unittest.mock.patch('database._client.get_firestore_client', return_value=client),
        ),
    )
)


# Post-window artifact sweep intent has the same bounded due-at query.
def _late_sweep_page_cursor(client, combo, trial):
    if combo.get('after') is not None:
        combo['after'] = client.snapshot('batch_privacy_late_sweeps/cursor-1', {'due_at': T0, 'execute_at': T0})


_add(
    DriverEntry(
        'database.batch_privacy_late_sweeps.due_jobs',
        base={'now': T0},
        neutrals={'limit': _LIMIT},
        domains={'execution': [False, True], 'after': [None, True]},
        setup=_late_sweep_page_cursor,
    )
)
_add(DriverEntry('database.batch_privacy_dead_letter_stock.count_dead_letters'))
_add(
    CoveredByEntry(
        'database.batch_privacy_dead_letter_stock.publish_dead_letter_stock',
        ('database.batch_privacy_dead_letter_stock.count_dead_letters',),
        'The Redis-admitted publisher delegates its only Firestore read to the aggregate count.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.batch_privacy_dead_letter_stock.publish_dead_letter_stock'],
    )
)
_add(
    DriverEntry(
        'database.privacy_check_metrics.observe_session_audio_overdue',
        base={'collection': ref_collection('session_audio_purge_jobs'), 'now': T0},
    )
)
_add(DriverEntry('database.privacy_check_metrics.observe_merge_cleanup', base={'now': T0}))
_add(
    DriverEntry(
        'database.session_audio_purge_jobs.delayed_delete_exists',
        base={'client': CLIENT, 'tx': ref_transaction(), 'uid': UID, 'cid': 'root'},
    )
)
_add(DriverEntry('database.session_audio_purge_jobs.shared_originals', base={'uid': UID}))
_add(DriverEntry('database.session_audio_purge_jobs.shared_page', base={'now': T0}))
# Deletes that still owe their erasure: one single-field ``accepted_at`` range in their queue.
_add(
    DriverEntry(
        'database.privacy_check_metrics.observe_erasures_overdue',
        base={'collection': ref_collection('conversation_erasure_jobs'), 'now': T0},
    )
)
_add(
    DriverEntry(
        'database.privacy_check_metrics.observe_post_window_pending',
        base={'phase': 'artifact_proof'},
        domains={
            'collection': [
                ref_collection('batch_privacy_late_sweeps'),
                ref_collection('conversation_batch_purge_jobs'),
            ],
            'schedule_field': ['due_at', 'execute_at', 'post_window_due_at'],
        },
    )
)
_add(
    CoveredByEntry(
        'database.batch_privacy_late_sweeps._execution_candidates',
        ('database.batch_privacy_late_sweeps.due_jobs',),
        'SCA-7909: pages the bounded execution due query with start_after, at most four pages a tick.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.batch_privacy_late_sweeps._execution_candidates'],
    )
)
_add(
    CoveredByEntry(
        'database.batch_privacy_late_sweeps.reconcile_batch_privacy_late_sweeps',
        ('database.batch_privacy_late_sweeps.due_jobs',),
        'The reconciler reuses the bounded due query; its per-intent artifact traversal uses owner_documents.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.batch_privacy_late_sweeps.reconcile_batch_privacy_late_sweeps'],
    )
)
# New-owner last call: one single-field ``expires_at`` range, soonest first.
_add(
    DriverEntry(
        'database.new_owner_offers.closing_between',
        base={'after': T0, 'until': T0 + timedelta(hours=24)},
        neutrals={'limit': _LIMIT},
    )
)
# Late-sweep census (SCA-6348): exact single-field range counts and oldest rows, the parked-proof
# count, and a bounded single-field equality scan of account_deleted intents. No composite index.
_add(DriverEntry('database.batch_privacy_late_sweeps.late_sweep_backlog', base={'now': T0}))
_add(
    CoveredByEntry(
        'database.batch_privacy_late_sweeps._count',
        ('database.batch_privacy_late_sweeps.late_sweep_backlog',),
        'Aggregates the census queries late_sweep_backlog builds; it adds no shape of its own.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.batch_privacy_late_sweeps._count'],
    )
)
_add(
    CoveredByEntry(
        'database.batch_privacy_late_sweeps._publish_backlog',
        ('database.batch_privacy_late_sweeps.late_sweep_backlog',),
        'Publishes gauges from the census; its only Firestore reads are late_sweep_backlog.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.batch_privacy_late_sweeps._publish_backlog'],
    )
)
# Operator re-drive of parked proofs: single-field equality on the cause, bounded.
_add(
    DriverEntry(
        'database.batch_privacy_late_sweeps.resolve_unresolved_proofs',
        base={'cause': 'scope_history_ambiguous', 'decision': 'retry'},
        neutrals={'limit': _LIMIT, 'dry_run': (True, 'reads the same rows; only skips the guarded updates')},
        domains={'include_dead_letters': [False, True]},
    )
)
# Play billing reconcile: one single-field ``next_check_at`` range, oldest first.
_add(DriverEntry('database.play_subscriptions.due_for_reconcile', neutrals={'now': _NOW, 'limit': _LIMIT}))
# Account deletion: single-field uid equality on the purchase and account-map collections.
_add(
    DriverEntry(
        'database.play_subscriptions.purge_account_records',
        base={'uid': UID, 'confirmed_since': datetime(2026, 1, 1, tzinfo=timezone.utc)},
    )
)
_add(DriverEntry('database.play_subscriptions.purchase_keys_for_uid', base={'uid': UID}))
# SCA-9589 Shopify prepaid grants: single-field equality lookups only (no composite index).
_add(
    DriverEntry(
        'database.shopify_prepaid_grants.grants_for_order', base={'order_id': '5550001'}, neutrals={'limit': _LIMIT}
    )
)
_add(
    DriverEntry(
        'database.shopify_prepaid_grants.grants_for_email_hash',
        base={'email_hash': 'a' * 64},
        neutrals={'limit': (5, 'auto-claim bound; fixed small positive, not filter-affecting')},
    )
)
_add(DriverEntry('database.shopify_prepaid_grants.grant_for_token_hash', base={'token_hash': 'b' * 64}))
_add(
    CoveredByEntry(
        'database.shopify_prepaid_grants._query',
        (
            'database.shopify_prepaid_grants.grants_for_order',
            'database.shopify_prepaid_grants.grants_for_email_hash',
            'database.shopify_prepaid_grants.grant_for_token_hash',
        ),
        'Private single-field equality query behind the three public lookups.',
    )
)
# The pager's separate operations database uses a built-in next_at index.
_add(DriverEntry('paging.store.due_deliveries', base={'now': T0}))
# Sealed owner groups use an existing single-field uid index on obligations.
_add(
    DriverEntry(
        'database.batch_pipeline_conversation_purge_scans.owner_candidates',
        base={'uid': UID},
    )
)
for _name in ('_claim', 'run_job'):
    _function = 'database.batch_pipeline_conversation_purge_scans.' + _name
    _add(
        CoveredByEntry(
            _function,
            covered_by=(
                'database.batch_pipeline_conversation_purge_scans.owner_candidates',
                'database.conversation_batch_purge_jobs.segment_records',
            ),
            reason='delegates owner discovery to owner_candidates and member journals to segment_records',
            expect_observed=False,
            body_digest=BODY_DIGEST[_function],
        )
    )
# Its durable per-segment erasure work: one equality filter inside a single obligation.
_add(
    DriverEntry(
        'database.conversation_batch_purge_jobs.segment_records',
        base={'job': 'shape-job', 'namespace': 'batch_pipeline_prod'},
        domains={'limit': [None, 20]},
    )
)
_add(
    CoveredByEntry(
        'database.conversation_batch_purge_jobs.RunProgress.pending_segments',
        covered_by=('database.conversation_batch_purge_jobs.segment_records',),
        reason='delegates its only stream to segment_records, which owns the recorded caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_batch_purge_jobs.RunProgress.pending_segments'],
    )
)
_add(
    CoveredByEntry(
        'database.conversation_batch_purge_jobs.RunProgress.segments',
        covered_by=('database.conversation_batch_purge_jobs.segment_records',),
        reason='delegates its only stream to segment_records, which owns the recorded caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_batch_purge_jobs.RunProgress.segments'],
    )
)
_add(
    CoveredByEntry(
        'database.conversation_batch_purge_jobs._drop_segment_records',
        covered_by=('database.conversation_batch_purge_jobs.segment_records',),
        reason='delegates its only stream to segment_records, which owns the recorded caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_batch_purge_jobs._drop_segment_records'],
    )
)
_add(
    CoveredByEntry(
        'database.conversation_batch_purge_jobs._owes_segments',
        covered_by=('database.conversation_batch_purge_jobs.segment_records',),
        reason='delegates its only stream to segment_records, which owns the recorded caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_batch_purge_jobs._owes_segments'],
    )
)
_add(
    CoveredByEntry(
        'database.conversation_batch_purge_jobs.owner_batch',
        covered_by=('database.conversation_batch_purge_jobs.owner_rows',),
        reason='reads the other jobs of its owner through owner_rows and picks its batch in memory',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_batch_purge_jobs.owner_batch'],
    )
)
_add(
    CoveredByEntry(
        'database.conversation_batch_purge_jobs.run_job',
        covered_by=('database.conversation_batch_purge_jobs.segment_records',),
        reason='delegates its only stream to segment_records, which owns the recorded caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_batch_purge_jobs.run_job'],
    )
)
_add(
    DriverEntry(
        'database.hidden_noise_counts.count_hidden_noise_by_day',
        base={'uid': UID, 'start_date': T0, 'end_date': T1},
        profiles=(CallerProfile('home-hidden-noise-counts', {}),),
        neutrals={'tz': (ZoneInfo('UTC'), 'in-memory day bucketing only; query shape is fixed')},
    )
)
_add(
    DriverEntry(
        'database.quiet_check_retirement.stop_quiet_checks_for_account',
        base={'uid': UID},
        neutrals={'page_size': _PAGE},
    )
)

_add(
    DriverEntry(
        'database.user_data_deletion.purge_selfheal_pilot_rows',
        base={'uid': UID},
    )
)

_add(
    DriverEntry(
        'database.user_data_deletion.purge_finalization_jobs',
        base={'uid': UID},
    )
)

_add(
    DriverEntry(
        'database.user_data_deletion._purge_outbox_matches',
        base={'collection': ref_collection('sync_reprocess_outbox'), 'value': UID},
        domains={'field': ['uid', 'receipt_owner_key']},
    )
)

_add(
    CoveredByEntry(
        'database.owner_data_registry._matches',
        covered_by=('database.user_data_deletion._purge_outbox_matches',),
        reason='one single-field owner equality with a limit, over the collections the storage registry declares',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.owner_data_registry._matches'],
    )
)

_add(
    CoveredByEntry(
        'database.owner_data_registry.erase_owner_records',
        covered_by=('database.user_data_deletion._purge_outbox_matches',),
        reason='walks the declared owner stores by account id or through _matches',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.owner_data_registry.erase_owner_records'],
    )
)

_add(
    CoveredByEntry(
        'database.owner_data_registry.remaining_owner_records',
        covered_by=('database.user_data_deletion._purge_outbox_matches',),
        reason='walks the declared owner stores by account id or through _matches',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.owner_data_registry.remaining_owner_records'],
    )
)

_add(
    DriverEntry(
        'database.account_deletion_creator_apps.creator_owned_apps',
        base={'uid': UID},
    )
)

_add(
    CoveredByEntry(
        'database.account_deletion_creator_apps.creator_owned_app_ids',
        covered_by=('database.account_deletion_creator_apps.creator_owned_apps',),
        reason='delegates creator-owned app enumeration directly to creator_owned_apps',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.account_deletion_creator_apps.creator_owned_app_ids'],
    )
)

_add(
    DriverEntry(
        'database.user_data_deletion.purge_keyed_notes_attempts',
        base={'uid': UID},
    )
)

_add(
    DriverEntry(
        'database.user_data_deletion._creator_drafts',
        base={'uid': UID},
    )
)

_add(
    CoveredByEntry(
        'database.user_data_deletion.purge_user_subtree',
        covered_by=(
            'database.account_deletion_creator_apps.creator_owned_apps',
            'database.user_data_deletion._creator_drafts',
            'database.user_data_deletion.purge_selfheal_pilot_rows',
            'database.user_data_deletion.purge_finalization_jobs',
            'database.user_data_deletion._purge_outbox_matches',
            'database.user_data_deletion.purge_keyed_notes_attempts',
        ),
        reason='delegates creator apps, pilot rows, finalization jobs, enrichment outbox and keyed notes to account sweep functions',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.user_data_deletion.purge_user_subtree'],
    )
)

# Authenticated pending-work projections use bounded, single-field owner queries.
_add(
    DriverEntry(
        'database.chunk_diagnostics.read_page',
        base={'uid': UID, 'window': 1000, 'now': T0},
        domains={'after': [None, 'a' * 64]},
    )
)
_add(
    DriverEntry(
        'database.processing_attention.list_items',
        base={'uid': UID},
        domains={'limit': [None, 100], 'start_after': [None, 'doc-1']},
        neutrals={'scan_limit': (100, 'bounds consumption of the same active-item scan')},
    )
)
_add(
    CoveredByEntry(
        'database.processing_attention._scan_pages',
        covered_by=('database.processing_attention.list_items',),
        reason='bounded page generator; list_items drives every query it builds',
    )
)


def _pending_owned_page(client, combo, trial):
    client.queue_results(
        [client.snapshot(f'users/{UID}/conversations/owned-{i}', {'status': 'processing'}) for i in range(100)]
    )
    client.queue_results([])


_add(
    DriverEntry(
        'database.processing_attention.pending_conversations',
        base={'uid': UID},
        neutrals={
            'exclude': (
                noop_true,
                'Caller predicate filters after the same status query; fixture exercises the continuation cursor',
            ),
        },
        setup=_pending_owned_page,
    )
)

_add(DriverEntry('database.account_deletion_transitions.read_agent_vm_migration_journals', base={'uid': UID}))
_add(
    DriverEntry(
        'database.go_queue_erase.readback',
        base={'now': T0, 'collection': ref_collection('account_deletions')},
    )
)

_add(
    DriverEntry(
        'database.conversation_deletion_feed.get_deleted_conversations_page',
        base={'uid': UID},
        domains={'deleted_since': [None, T0], 'after': [None, (T0, 'doc-1')]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.action_item_sync.get_action_items_sync_page',
        base={'uid': UID},
        domains={'updated_since': [None, T0], 'after': [None, (T0, 'doc-1')]},
        neutrals={'limit': _LIMIT, 'budget': _BUDGET},
    )
)
_add(
    CoveredByEntry(
        'database.action_items._apply_action_item_date_filters',
        covered_by=('database.action_items.get_action_items',),
        reason='pure query-builder helper; it only attaches wheres and the terminal '
        'stream executes inside get_action_items, so it never appears as a caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.action_items._apply_action_item_date_filters'],
    )
)
_add(
    CoveredByEntry(
        'database.action_items._count_query',
        covered_by=('database.action_items.get_action_items',),
        reason='count aggregation wrapper observed inside the get_action_items driver only',
    )
)
_add(
    CoveredByEntry(
        'database.action_items._harvest_legacy_docs',
        covered_by=('database.action_items.get_action_items',),
        reason='runs on every call but delegates its terminal stream to _count_query/'
        '_iter_query_pages, so those helpers own the recorded caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.action_items._harvest_legacy_docs'],
    )
)
_add(
    CoveredByEntry(
        'database.action_items._iter_query_pages',
        covered_by=(
            'database.action_items.create_action_item',
            'database.action_items.get_action_item_ids',
            'database.action_items.get_active_action_item_by_description',
            'database.action_items.get_visible_action_item_refs',
            'database.action_items.iter_all_action_items',
        ),
        reason='page iterator reached by each listed consumer driver',
    )
)
_add(
    CoveredByEntry(
        'database.action_items._probe_legacy_completion_rows',
        covered_by=('database.action_items.get_action_items',),
        reason='runs on every call but its terminal stream is recorded under '
        '_count_query/_iter_query_pages, which own the caller frame',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.action_items._probe_legacy_completion_rows'],
    )
)
_add(
    CoveredByEntry(
        'database.action_items._stream_action_items_bounded',
        covered_by=(
            'database.action_items.get_action_items',
            'database.action_items.get_action_items_by_conversation',
        ),
        reason='bounded stream wrapper observed inside both listed consumers',
    )
)


def _seed_action_items_control(client, combo, trial):
    """Trial 0 leaves the control document absent (generation 0).

    Trial 1 seeds ``task_intelligence_control/state`` with a nonzero
    ``account_generation`` so the idempotency lookup adds its
    ``account_generation ==`` predicate and the two-equality shape is
    captured instead of only the single-field ``idempotency_key`` query.
    """
    if trial == 1:
        client.documents[f'users/{UID}/task_intelligence_control/state'] = {'account_generation': 2}


_add(
    DriverEntry(
        'database.action_items.create_action_item',
        base={'uid': UID, 'action_item_data': {'description': 'shape-task'}},
        domains={'idempotency_key': [None, 'shape-key']},
        neutrals={
            'document_id': (None, 'optional doc id; absent does not change query'),
            'reuse_finished': (True, 'filters streamed key matches in Python; query unchanged'),
            'check_undo_removals': (False, 'adds only owner-scoped removal marker and conversation point reads'),
        },
        setup=_seed_action_items_control,
        trials=2,
    )
)
_add(
    DriverEntry(
        'database.action_items.delete_action_items_for_conversation', base={'uid': UID, 'conversation_id': 'conv-1'}
    )
)
_add(
    DriverEntry(
        'database.action_items.get_action_item_ids',
        base={'uid': UID},
        domains={'product': [False, True]},
        neutrals={'budget': _BUDGET},
    )
)
_add(
    DriverEntry(
        'database.action_item_dedup.probe_recent_dedup_ids',
        base={'uid': UID, 'cutoff': T0},
        neutrals={'excluded_conversation_ids': (set(), 'Python-only exclusion after bounded timestamp queries')},
    )
)
_add(
    DriverEntry(
        'database.action_items.get_action_items',
        base={'uid': UID},
        domains={
            'conversation_id': [None, 'conv-1'],
            'completed': [None, False, True],
            'start_date': [None, T0],
            'end_date': [None, T1],
            'due_start_date': [None, T0],
            'due_end_date': [None, T1],
            'probe_filtered_legacy': [False, True],
        },
        neutrals={
            'limit': _LIMIT_OPT,
            'offset': _OFFSET,
            'budget': _BUDGET,
            'extra_fields': _EXTRA_FIELDS,
            'preserve_missing_owner': (
                False,
                'Python-only post-read owner default preservation; query shape unchanged',
            ),
            'fill_with_completed': (True, 'False only skips the completed read; no query shape of its own'),
            'check_recording': (True, 'reads one conversation document by id; no query of its own'),
        },
    )
)
_add(
    DriverEntry(
        'database.action_items.get_action_items_by_conversation',
        base={'uid': UID, 'conversation_id': 'conv-1'},
        neutrals={'extra_fields': _EXTRA_FIELDS},
    )
)
_add(
    DriverEntry(
        'database.action_items.get_action_items_count_by_conversation', base={'uid': UID, 'conversation_id': 'conv-1'}
    )
)
_add(
    DriverEntry(
        'database.action_items.get_active_action_item_by_description', base={'uid': UID, 'description': 'shape-task'}
    )
)
_add(DriverEntry('database.action_items.get_pending_apple_reminders_sync', base={'uid': UID}))
_add(DriverEntry('database.action_items.has_completed_action_item', base={'uid': UID}))
_add(
    DriverEntry(
        'database.action_items.get_visible_action_item_refs',
        base={'uid': UID},
        domains={'completed': [False, True]},
        neutrals={'budget': _BUDGET, 'extra_fields': _EXTRA_FIELDS},
    )
)
_add(DriverEntry('database.action_items.iter_all_action_items', base={'uid': UID}))
_add(
    DriverEntry(
        'database.action_items.retire_action_items_for_conversation',
        base={'uid': UID, 'conversation_id': 'conv-1', 'active_ids': ['id-1', 'id-2']},
        neutrals={'replacements': (None, 'optional rename map; not filter-affecting')},
    )
)
_add(DriverEntry('database.action_items.unlock_all_action_items', base={'uid': UID}, domains={'limit': [None, 100]}))

_add(DriverEntry('database.advice.mark_all_advice_read', base={'uid': UID}))

_add(DriverEntry('database.announcements.get_app_changelogs', base={'from_version': '1.0.0', 'to_version': '2.0.0'}))
_add(DriverEntry('database.announcements.get_dismissed_announcement_ids', base={'uid': UID}))
_add(
    DriverEntry(
        'database.announcements.get_pending_announcements',
        base={'uid': UID, 'app_version': '2.0.0', 'platform': 'ios', 'trigger': 'on_open'},
        domains={'firmware_version': [None, '2.0.0'], 'device_model': [None, 'devkit']},
    )
)
_add(
    DriverEntry(
        'database.announcements.get_recent_changelogs',
        domains={'max_version': [None, '2.0.0']},
        neutrals={'limit': _LIMIT},
    )
)

_add(DriverEntry('database.apps.get_api_key_by_hash_db', base={'app_id': 'app-1', 'hashed_key': 'hash-1'}))
_add(DriverEntry('database.apps.get_app_chat_message_sent_usage_count_db', base={'app_id': 'app-1'}))
_add(DriverEntry('database.apps.get_app_memory_created_integration_usage_count_db', base={'app_id': 'app-1'}))
_add(DriverEntry('database.apps.get_app_memory_prompt_usage_count_db', base={'app_id': 'app-1'}))
_add(DriverEntry('database.apps.get_app_usage_count_db', base={'app_id': 'app-1'}))
_add(DriverEntry('database.apps.get_app_reviews_from_db', base={'app_id': 'app-1'}))
_add(DriverEntry('database.apps.get_app_usage_history_db', base={'app_id': 'app-1'}))
_add(
    DriverEntry(
        'database.apps.get_apps_for_tester_db', base={'uid': UID}, setup=_seed(f'testers/{UID}', {'apps': ['app-1']})
    )
)
_add(DriverEntry('database.apps.get_audio_apps_count', base={'app_ids': ['app-1', 'app-2']}))
_add(DriverEntry('database.apps.get_omi_persona_apps_by_uid_db', base={'uid': UID}))
_add(DriverEntry('database.apps.get_omi_personas_by_uid_db', base={'uid': UID}))
_add(DriverEntry('database.apps.get_personas_by_uid_db', base={'uid': UID}))
_add(DriverEntry('database.apps.get_persona_by_twitter_handle_db', base={'handle': 'shape-handle'}))
_add(DriverEntry('database.apps.get_persona_by_uid_db', base={'uid': UID}))
_add(DriverEntry('database.apps.get_persona_by_username_db', base={'username': 'shape-name'}))
_add(
    DriverEntry(
        'database.apps.get_persona_by_username_twitter_handle_db',
        base={'username': 'shape-name', 'handle': 'shape-handle'},
    )
)
_add(DriverEntry('database.apps.get_personas_by_username_db', base={'persona_id': 'persona-1'}))
_add(DriverEntry('database.apps.persona_username_owners_db', base={'username': 'shape-name'}))
_add(DriverEntry('database.apps.username_owner_db', base={'username': 'shape-name'}))
_add(DriverEntry('database.apps.reviewed_app_ids_by_uid', base={'uid': UID}))
_add(
    CoveredByEntry(
        'database.apps.claim_username',
        covered_by=('database.apps.persona_username_owners_db',),
        reason='reads persona docs only through persona_username_owners_db, then claims the Redis latch',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.apps.claim_username'],
    )
)
_add(DriverEntry('database.apps.get_popular_apps_db'))
_add(DriverEntry('database.apps.get_private_apps_db', base={'uid': UID}))
_add(DriverEntry('database.apps.get_public_approved_apps_db'))
_add(
    CoveredByEntry(
        'database.apps._fetch_public_approved_apps',
        covered_by=('database.apps.get_public_approved_apps_db',),
        reason='the catalog cache fill delegates its only stream to get_public_approved_apps_db',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.apps._fetch_public_approved_apps'],
    )
)
_add(DriverEntry('database.apps.get_public_unapproved_apps_db', base={'uid': UID}))
_add(
    DriverEntry(
        'database.apps.get_unapproved_public_apps_db',
        neutrals={'review_versions': (False, 'adds revision metadata to returned snapshots after the same query')},
    )
)
_add(
    CoveredByEntry(
        'database.marketplace_drafts.queue',
        covered_by=('database.apps.get_unapproved_public_apps_db',),
        reason='The public moderation queue streams submissions alongside legacy records.',
        expect_observed=True,
    )
)
_add(DriverEntry('database.apps.get_user_persona_by_uid', base={'uid': UID}))
_add(DriverEntry('database.apps.list_api_keys_db', base={'app_id': 'app-1'}))
_add(DriverEntry('database.apps.migrate_app_owner_id_db', base={'new_id': 'new-1', 'old_id': 'old-1'}))
_add(
    DriverEntry(
        'database.apps.search_apps_db',
        base={'uid': UID},
        domains={
            'category': [None, 'cat-1'],
            'capability': [None, 'cap-1'],
            'my_apps': [False, True],
            'installed_apps': [False, True],
            'enabled_app_ids': [None, ['app-1'], ['app-1', 'app-2'], [f'app-{i}' for i in range(31)]],
        },
        patchers=(
            _memory_cache_passthrough('database.apps.get_memory_cache'),
            _redis_noop('database.apps.get_public_approved_apps_cache'),
            _redis_noop('database.apps.set_public_approved_apps_cache'),
        ),
    )
)

_add(DriverEntry('database.calendar_meetings.delete_old_meetings', base={'uid': UID, 'before_date': T0}))
_add(
    DriverEntry(
        'database.calendar_meetings.get_meeting_id_by_calendar_event',
        base={'uid': UID, 'calendar_event_id': 'ev-1', 'calendar_source': 'gcal'},
    )
)
_add(
    DriverEntry(
        'database.calendar_meetings.get_meetings_in_time_range', base={'uid': UID, 'start_time': T0, 'end_time': T1}
    )
)
_add(
    DriverEntry(
        'database.calendar_meetings.mark_device_meetings_removed',
        base={'uid': UID, 'calendar_source': 'ios_calendar', 'start_date': T0, 'end_date': T1, 'now': T0},
        neutrals={
            'live_event_ids': (set(), 'Python-only membership check after the bounded start_time range query'),
            'scan_limit': _LIMIT,
        },
    )
)
_add(
    DriverEntry(
        'database.calendar_meetings.list_meetings',
        base={'uid': UID},
        domains={'start_date': [None, T0], 'end_date': [None, T1], 'newest_first': [False, True]},
        neutrals={'limit': _LIMIT},
    )
)

_add(
    DriverEntry(
        'database.candidate_integration_outbox.list_candidate_integration_dispatches',
        base={'uid': UID, 'account_generation': 1},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.candidate_integration_outbox.list_candidate_integration_sweep_rows',
        domains={'status': ['failed', 'pending', 'processing']},
        neutrals={
            'limit': _LIMIT,
            'start_after_path': (
                None,
                'document-name cursor is absent on the first page and does not add a filter',
            ),
        },
    )
)
_add(
    DriverEntry(
        'database.candidates.list_candidates',
        base={'uid': UID},
        neutrals={'limit': _LIMIT, 'offset': _OFFSET},
        profiles=(
            CallerProfile(
                'candidate-list',
                {'status': [None] + list(CandidateStatus), 'account_generation': [0, 1]},
            ),
        ),
    )
)


def _candidates_page_cursor(client, combo, trial):
    if combo.get('cursor') is not None:
        combo['cursor'] = client.snapshot(f'users/{UID}/candidates/cursor-1', {'created_at': T0})


_add(
    DriverEntry(
        'database.candidates.list_candidates_compatibility_page',
        base={'uid': UID, 'account_generation': 1},
        domains={'cursor': [None, True]},
        neutrals={'limit': _LIMIT},
        setup=_candidates_page_cursor,
    )
)

_add(DriverEntry('database.chat.acquire_chat_session', base={'uid': UID}, domains={'app_id': [None, 'app-1']}))
_add(
    DriverEntry(
        'database.chat.add_app_message',
        base={'text': 'shape-text', 'app_id': 'app-1', 'uid': UID},
        domains={'conversation_id': [None, 'conv-1']},
        neutrals={
            'proactivity_item_id': (None, 'internal message mapping only; does not change query shape'),
            'request_id': (None, 'ownership fencing only; does not change query shape'),
            'owner_token': (None, 'ownership fencing only; does not change query shape'),
            'owner_epoch': (None, 'durable ownership fence only; does not change chat-session query shape'),
            'delivery_key': (None, 'names the stored document only; does not change query shape'),
        },
    )
)
_add(
    DriverEntry(
        'database.chat.add_integration_chat_message', base={'text': 'shape-text', 'app_id': 'app-1', 'uid': UID}
    )
)
_add(
    DriverEntry(
        'database.chat.batch_delete_messages',
        base={'parent_doc_ref': ref_document('users/shape-user')},
        domains={'app_id': [None, 'app-1'], 'chat_session_id': [None, 'sess-1']},
        neutrals={'batch_size': _PAGE},
    )
)
_add(
    DriverEntry(
        'database.chat.clear_chat',
        base={'uid': UID},
        domains={'app_id': [None, 'app-1'], 'chat_session_id': [None, 'sess-1']},
        setup=_seed(f'users/{UID}', {'fcm_token': 'legacy-1'}),
    )
)
_add(
    DriverEntry(
        'database.chat.delete_chat_session',
        base={'uid': UID, 'chat_session_id': 'sess-1'},
        domains={'cascade_messages': [False, True]},
        setup=_seed(f'users/{UID}/chat_sessions/sess-1', {'app_id': 'app-1'}),
    )
)
_add(
    DriverEntry(
        'database.chat.delete_messages',
        base={'uid': UID},
        domains={'app_id': [None, 'app-1'], 'session_id': [None, 'sess-1']},
    )
)
_add(
    DriverEntry(
        'database.chat.get_app_messages',
        base={'uid': UID, 'app_id': 'app-1'},
        domains={'include_conversations': [False, True], 'for_model': [False, True]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.chat_context_reads.get_cache_aligned_messages',
        base={'uid': UID},
        domains={'app_id': [None, 'app-1'], 'chat_session_id': [None, 'sess-1']},
    )
)
_add(
    DriverEntry(
        'database.chat.get_chat_files',
        base={'uid': UID},
        domains={'files_id': [None, ['file-1'], ['file-1', 'file-2']]},
    )
)
_add(
    DriverEntry(
        'database.chat.get_chat_files_desc',
        base={'uid': UID},
        domains={'files_id': [None, ['file-1'], ['file-1', 'file-2']]},
        neutrals={'limit': _LIMIT},
    )
)
_add(DriverEntry('database.chat.get_chat_session', base={'uid': UID}, domains={'app_id': [None, 'app-1']}))
_add(
    DriverEntry(
        'database.chat.get_shared_file_ids',
        base={'uid': UID, 'exclude_session_id': 's1', 'file_ids': ['f1']},
        domains={'transaction': [None, ref_transaction()]},
    )
)
_add(
    CoveredByEntry(
        'database.chat.unlink_session_files',
        covered_by=('database.chat.get_shared_file_ids',),
        reason='Only the shared-link lookup queries a collection. Session and file reads use document references.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.chat.unlink_session_files'],
    )
)
_add(DriverEntry('database.chat.get_session_ids_with_files', base={'uid': UID}, domains={'app_id': [None, 'app-1']}))
_add(
    DriverEntry(
        'database.chat.get_chat_sessions',
        base={'uid': UID},
        domains={'app_id': [None, 'app-1'], 'starred': [None, False, True]},
        neutrals={'limit': _LIMIT, 'offset': _OFFSET},
    )
)
_add(DriverEntry('database.chat.get_chats_to_migrate', base={'uid': UID, 'target_level': 'level-2'}))
_add(
    DriverEntry(
        'database.chat.get_message',
        base={'uid': UID, 'message_id': 'msg-1'},
        neutrals={'public': (False, 'refuses the row after the reads; no filter effect')},
    )
)
_add(
    DriverEntry(
        'database.chat.get_messages',
        base={'uid': UID},
        domains={
            'for_model': [False, True],
            'include_conversations': [False, True],
            'app_id': [None, 'app-1'],
            'chat_session_id': [None, 'sess-1'],
        },
        neutrals={'limit': _LIMIT, 'offset': _OFFSET, 'budget': _BUDGET},
    )
)


def _seed_reconcile_cursor(client, combo, trial):
    client.documents[f'users/{UID}/messages/msg-1'] = {
        'created_at': T0,
        'plugin_id': combo.get('app_id'),
        'chat_session_id': combo.get('chat_session_id'),
    }


_add(
    DriverEntry(
        'database.chat.get_messages_reconcile_page',
        base={'uid': UID},
        domains={
            'cursor_message_id': [None, 'msg-1'],
            'app_id': [None, 'app-1'],
            'chat_session_id': [None, 'sess-1'],
        },
        neutrals={'limit': _LIMIT},
        setup=_seed_reconcile_cursor,
    )
)
_add(DriverEntry('database.chat.iter_all_messages', base={'uid': UID}, neutrals={'batch_size': _PAGE}))
_add(
    DriverEntry(
        'database.chat.save_message',
        base={'uid': UID, 'text': 'shape-text', 'sender': 'user'},
        domains={'app_id': [None, 'app-1'], 'session_id': [None, 'sess-1']},
        neutrals={
            'metadata': (None, 'optional payload; not filter-affecting'),
            'content_blocks': (None, 'optional payload; not filter-affecting'),
            'client_message_id': (None, 'optional dedupe id; not filter-affecting'),
            'message_source': (None, 'provenance payload; not filter-affecting'),
            'journal_revision': (None, 'journal bookkeeping; not filter-affecting'),
        },
    )
)
_add(
    DriverEntry(
        'database.voice_inbox.list_routed_messages',
        base={'uid': UID, 'key_id': 'key-1'},
        domains={'status': ['pending', 'delivered', 'all'], 'created_after': [None, T0]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.voice_inbox.reassign_recent_pending',
        base={'uid': UID, 'old_key_id': 'key-1', 'new_key_id': 'key-2', 'new_agent_name': 'Hermes'},
        neutrals={'window': (timedelta(hours=1), 'shifts the created_at bound only; not shape-affecting')},
    )
)
_add(
    DriverEntry(
        'database.voice_inbox.list_recent_chat',
        base={'uid': UID, 'until': T0},
        neutrals={
            'window': (timedelta(minutes=15), 'shifts the created_at bound only; not shape-affecting'),
            'limit': _LIMIT,
        },
    )
)
_add(DriverEntry('database.lead_agent.find_listening_keys', base={'uid': UID}))
_add(DriverEntry('database.lead_agent.list_event_keys', base={'uid': UID, 'event': 'conversation.ready'}))
_add(DriverEntry('database.button_agents._rows', base={'uid': UID, 'firestore_client': None}))
_add(DriverEntry('database.button_agents.list_receivers', base={'uid': UID}))
_add(DriverEntry('database.button_agents.find_receiver', base={'uid': UID, 'agent': 'chatgpt'}))
_add(DriverEntry('database.button_agents.disconnect_agent', base={'uid': UID, 'agent': 'chatgpt'}))
_add(
    DriverEntry(
        'database.button_agents.save_subscription',
        base={
            'uid': UID,
            'subscription_id': 'sub_1',
            'agent': 'chatgpt',
            'url': 'https://connectors.api.openai.com/events/1',
            'secret': 'whsec_1',
            'grant_id': 'grant-1',
            'expires_at': T0,
        },
    )
)
_add(DriverEntry('database.chat.update_message_rating', base={'uid': UID, 'message_id': 'msg-1', 'rating': 1}))

_add(
    DriverEntry(
        'database.chat_first_delivery_attempts.repair_transient_dead_letters',
        base={'uid': UID, 'account_generation': 1, 'now': T0},
        neutrals={'limit': _LIMIT, 'requeue': _NOOP},
    )
)
_add(
    DriverEntry(
        'database.chat_first_intents.fetch_ready_intent_batch',
        base={'uid': UID, 'account_generation': 0},
        domains={
            'exclude_block_types': [None, {'block-1'}],
            'deferred_intent_ids': [None, {'intent-1'}],
            'now': [None, T0],
        },
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.chat_first_intents.fetch_ready_intents',
        base={'uid': UID, 'account_generation': 0},
        domains={'exclude_block_types': [None, {'block-1'}], 'now': [None, T0]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.chat_first_intents.has_active_sparse_cold_start_sequence', base={'uid': UID, 'account_generation': 0}
    )
)
_add(
    DriverEntry(
        'database.chat_first_intents.has_cold_start_intent_created_on',
        base={'uid': UID, 'account_generation': 0, 'date_value': D0},
    )
)
_add(
    DriverEntry(
        'database.chat_first_intents.release_due_deferrals',
        base={'uid': UID, 'account_generation': 0, 'now': T0},
        domains={'subject': [None, ChatFirstSubject(kind='task', id='sub-1')]},
    )
)

_add(
    DriverEntry(
        'database.conversation_finalization_jobs._conversation_has_finalization_content',
        base={
            'uid': UID,
            'conversation': {'transcript_segments': []},
            'conversation_ref': ref_document(f'users/{UID}/conversations/conv-1'),
            'transaction': ref_transaction(),
        },
    )
)
_add(
    CoveredByEntry(
        'database.conversation_finalization_jobs._create_or_get_finalization_intent_txn',
        covered_by=('database.conversation_finalization_jobs._conversation_has_finalization_content',),
        reason='orchestrator whose only collection query is the directly driven content probe; '
        'silent-backfill row/session/owner/privacy/job fences add transaction-bound direct document reads only; '
        'reconnect expiry changes deadline arithmetic and the protocol pin adds only a job payload field. '
        'pilot replay reads a bound job by document ID before eligibility checks, with no new collection query',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversation_finalization_jobs._create_or_get_finalization_intent_txn'],
    )
)


# Each candidate-query builder evaluates the lever once per invocation. Two
# trials capture the exact off shape and the additive on shape, independent of
# the operator's environment. Cursor domains run through both trials.
def _finjob_candidate_lever_trials(client):
    states = cycle((False, True))
    return unittest.mock.patch(
        'database.conversation_finalization_jobs._candidate_queries_enabled',
        side_effect=lambda: next(states),
    )


_add(
    DriverEntry(
        'database.conversation_finalization_jobs.get_abandoned_byok_job_candidates',
        base={'abandoned_after': timedelta(minutes=10)},
        domains={'resume_after_path': [None, 'users/shape-user/jobs/job-1']},
        neutrals={'limit': _LIMIT, 'max_scan': (200, 'scan bound; fixed, not filter-affecting')},
        trials=2,
        patchers=(_finjob_candidate_lever_trials,),
    )
)
_add(DriverEntry('database.conversation_finalization_jobs.get_finalization_job_summary'))
for _queue_age_read, _queue_age_reason in (
    ('_walk', 'Called by the summary; later pages only add start_after on the same created_at order.'),
    ('queue_ages', 'Called by the summary; the walk and one COUNT over two equalities.'),
):
    _add(
        CoveredByEntry(
            f'database.finalization_queue_age.{_queue_age_read}',
            ('database.conversation_finalization_jobs.get_finalization_job_summary',),
            _queue_age_reason,
        )
    )
_add(
    DriverEntry(
        'database.transcript_part_retirement.sweep_due_parts',
        base={'now': T0},
        domains={'raise_on_error': [False, True]},
    )
)

_add(
    DriverEntry(
        'database.transcript_search.read_transcript_search_page',
        base={'uid': UID, 'query': 'invoice'},
        domains={
            'start_date': [None, T0],
            'end_date': [None, T1],
            'not_before': [None, T0],
            'owner_view': [False, True],
        },
        neutrals={
            'cursor': _CURSOR,
            'budget': (
                ListReadBudget(deadline_monotonic=12.0, max_documents=50, clock=lambda: 0.0),
                'required bounded scan budget; frozen clock, fresh per driver trial',
            ),
        },
    )
)


def _byok_reclaim_cursor(client, combo, trial):
    if trial:
        path = 'conversation_finalization_jobs/reclaim-cursor'
        client.documents[path] = {'created_at': T0}
        for status in ('queued', 'leased'):
            client.documents[f'conversation_recovery_state/byok_reclaim_{status}'] = {
                'resume_after_path': path,
                'generation': 1,
            }


_add(
    DriverEntry(
        'database.conversation_finalization_jobs.recover_stranded_byok_jobs',
        neutrals={'limit': _LIMIT},
        setup=_byok_reclaim_cursor,
        trials=2,
        patchers=(_finjob_candidate_lever_trials,),
    )
)


def _replay_cursor(client, combo, trial):
    if trial:
        client.documents['conversation_recovery_state/finalization_replay'] = {
            'cursor': {'reconcile_after_at': T0, 'job_id': 'cursor-row'},
            'generation': 1,
        }


_add(
    DriverEntry(
        'database.conversation_finalization_jobs.get_finalization_replay_candidates',
        neutrals={'limit': _LIMIT},
        setup=_replay_cursor,
        trials=2,
    )
)
_add(DriverEntry('database.conversation_finalization_jobs.get_finalization_replay_oldest_overdue_age_seconds'))


def _due_marker_cursor(client, combo, trial):
    if trial:
        path = 'conversation_finalization_jobs/due-marker-cursor'
        client.documents[path] = {'created_at': T0}
        for status in ('queued', 'leased'):
            client.documents[f'conversation_recovery_state/due_marker_{status}'] = {
                'resume_after_path': path,
                'generation': 1,
            }


_add(
    DriverEntry(
        'database.finalization_due_marker_sweep.remark_missing_due_markers',
        domains={'now': [T0]},
        neutrals={
            'limit': _LIMIT,
            'stale_after': (timedelta(hours=24), 'age bound; with the pinned now the cutoff is fixed, shape unchanged'),
        },
        setup=_due_marker_cursor,
        trials=2,
    )
)
_add(
    DriverEntry(
        'database.conversation_finalization_jobs.get_meeting_receipt_backfill_candidates',
        domains={'resume_after_path': [None, 'users/shape-user/receipts/r-1']},
        neutrals={'limit': _LIMIT, 'max_scan': (200, 'scan bound; fixed, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.conversation_finalization_jobs.get_meeting_receipt_reconcile_candidates',
        domains={'now': [None, T0]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.conversation_finalization_jobs.get_stale_processing_orphan_candidates',
        base={'stale_after': timedelta(minutes=10)},
        domains={'resume_after_path': [None, 'users/shape-user/jobs/job-1']},
        neutrals={'limit': _LIMIT, 'max_scan': (200, 'scan bound; fixed, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.conversation_finalization_jobs.scan_in_progress_conversations',
        domains={
            'resume_after_path': [None, 'users/shape-user/conversations/c-1'],
            'content_due_before': [None, T0],
            'finished_before': [None, T0],
        },
        neutrals={'page_size': _PAGE, 'max_scan': (200, 'scan bound; fixed, not filter-affecting')},
        trials=2,
        patchers=(_finjob_candidate_lever_trials,),
    )
)
_add(
    DriverEntry(
        'database.conversation_scan.iter_conversations',
        base={'uid': UID},
        profiles=SCAN_PROFILES,
        neutrals={
            'limit': (1000, 'visible-row work bound; fixed, not filter-affecting'),
            'batch': (1, 'page size; fixed small so one queued row forces a cursor page'),
            'budget': (
                ListReadBudget(
                    deadline_monotonic=12.0,
                    max_documents=2000,
                    clock=lambda: 0.0,
                    started_monotonic=0.0,
                ),
                'required scan budget; frozen clock, deep-copied fresh per trial',
            ),
        },
        setup=_queue_conversation_scan_pages,
    )
)
_add(
    DriverEntry(
        'database.conversation_scan.people_stats_scan',
        base={'uid': UID},
        profiles=(RECIPE_PROFILES[0],),
        neutrals={
            'budget': (
                ListReadBudget(
                    deadline_monotonic=12.0,
                    max_documents=2000,
                    clock=lambda: 0.0,
                    started_monotonic=0.0,
                ),
                'required scan budget; frozen clock, deep-copied fresh per trial',
            ),
        },
        setup=_queue_conversation_scan_page,
    )
)
_add(
    DriverEntry(
        'database.conversation_scan.speaker_browse_scan',
        base={'uid': UID},
        profiles=(RECIPE_PROFILES[1],),
        neutrals={
            'matches': (None, 'in-memory speaker predicate after hydration'),
            'can_recover_locked': (None, 'in-memory lock eligibility predicate after hydration'),
            'budget': (
                ListReadBudget(
                    deadline_monotonic=12.0,
                    max_documents=2000,
                    clock=lambda: 0.0,
                    started_monotonic=0.0,
                ),
                'required scan budget; frozen clock, deep-copied fresh per trial',
            ),
        },
        setup=_queue_conversation_scan_page,
    )
)

_add(
    DriverEntry(
        'database.conversation_markers.has_markers',
        base={'uid': UID},
        neutrals={
            'timeout_limit': (2.0, 'bounds transcript RPCs only'),
            'budget': (None, 'timeout and accounting only'),
            'client': (None, 'defaults to the shared Firestore client'),
        },
    )
)
_add(
    DriverEntry(
        'database.conversation_markers.list_visibility',
        base={'uid': UID, 'ids': ['card-1', 'card-2']},
    )
)
_add(
    DriverEntry(
        'database.conversation_markers.deleted_ids',
        base={'uid': UID},
        domains={
            'compact': [False, True],
            'ids': [[f'card-{i}' for i in range(size)] for size in (12, 50)],
        },
        setup=lambda client, combo, trial: client.queue_results(
            [client.snapshot(f'users/{UID}/deleted_conversations/card-1', {'id': 'card-1'})]
        ),
        neutrals={
            'budget': (
                ListReadBudget(route='daily_summaries', deadline_monotonic=12.0, clock=lambda: 0.0),
                'fixed recap budget; ID count selects the single marker probe or bounded history window',
            ),
            'merged': (None, 'only projects extra fields on the same document IDs'),
            'export_context': (None, 'export timeout and retry accounting only'),
            'reserve': (None, 'composer read allowance and timeout only'),
            'timeout_limit': (2.0, 'per-attempt timeout only; same query'),
            'query_retry_timeout_limit': (None, 'only changes the timeout on a retried ID query'),
            'read_deadline': (None, 'bounds transcript RPCs only'),
            'batch_get': (False, 'point reads need no query index'),
            'client': (None, 'defaults to the shared Firestore client'),
        },
    )
)
_add(
    CoveredByEntry(
        'database.conversations._collect_visible_conversation_page',
        covered_by=(
            'database.conversations.get_conversations',
            'database.conversations.get_conversations_without_photos',
        ),
        reason='page collector observed inside both listed consumers',
    )
)
_BOOKMARK_PROOF_REASON = (
    'SCA-6364 bookmark proof over the consumer list query itself: the same filters and created_at DESC order with '
    '__name__ DESC made explicit, positioned by end_at/start_after and counted with count(), so the same composite '
    'index as the offset and cursor pages. It runs only with a bookmark lever on, offset > 0 and a list_route, all '
    'held neutral by the list drivers; emulator coverage: tests/integration/test_conversation_list_bookmark_emulator.py'
)
for _bookmark_fn in ('fill_offset_page', '_fill_in_snapshot', '_shadow', 'count_through', 'ids_through'):
    _add(
        CoveredByEntry(
            f'database.conversation_list_bookmarks.{_bookmark_fn}',
            covered_by=('database.conversations.get_conversations_without_photos',),
            reason=_BOOKMARK_PROOF_REASON,
            expect_observed=False,
            body_digest=BODY_DIGEST[f'database.conversation_list_bookmarks.{_bookmark_fn}'],
        )
    )
_add(
    CoveredByEntry(
        'database.conversations._PageFill._run',
        covered_by=(
            'database.conversations.get_conversations',
            'database.conversations.get_conversations_without_photos',
        ),
        reason='shared page fill for the offset and cursor paths (the cursor collector only builds its start_after bookmark query); offset window and start_after refills observed inside both listed consumers',
    )
)
_add(
    CoveredByEntry(
        'database.conversations._PageFill._run_lean',
        covered_by=(
            'database.conversations.get_conversations',
            'database.conversations.get_conversations_without_photos',
        ),
        reason='lean refill of the same page fill: the consumer query with a field projection and a start_after bookmark, so the same filters, order and index as the full-document refill observed inside both listed consumers; it runs only under a request budget, which the drivers hold neutral',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations._PageFill._run_lean'],
    )
)
_add(
    CoveredByEntry(
        'database.conversation_visibility_counts.count_hidden',
        covered_by=('database.conversations.get_conversations_count',),
        reason='tombstone count query invoked by the count driver on every combo',
    )
)
_add(
    CoveredByEntry(
        'database.conversation_visibility_counts.count_early_with_geolocation',
        covered_by=('database.conversations.count_conversations_with_geolocation',),
        reason='equality reads of the marked rows that the geolocation count leaves out',
    )
)
_add(
    DriverEntry(
        'database.conversations.discover_public_conversation_owner',
        base={'conversation_id': 'conv-1'},
        domains={'cached_uid': ['', UID]},
    )
)
_add(DriverEntry('database.conversations.count_conversations_with_geolocation', base={'uid': UID}))
_add(DriverEntry('database.conversations.delete_conversation_photos', base={'uid': UID, 'conversation_id': 'conv-1'}))
_add(
    DriverEntry(
        'database.conversations.delete_imported_limitless_conversations',
        base={'uid': UID},
        neutrals={'batch_size': (200, 'Firestore WriteBatch commit size; same query and index')},
    )
)
_add(
    DriverEntry(
        'database.conversations.get_closest_conversation_to_timestamps',
        base={'uid': UID, 'start_timestamp': 1767225600, 'end_timestamp': 1767312000},
        neutrals={
            'window_seconds': (600, 'range bound value only; same fields and order'),
            'eligible': (None, 'in-memory post-filter; not part of the query'),
            'exclude_recording_denied': (
                True,
                'opt-in in-memory post-filter for fenced batch projector; same query and index',
            ),
        },
    )
)
_add(
    CoveredByEntry(
        'database.conversations.get_closest_fenced_conversation_to_timestamps',
        ('database.conversations.get_closest_conversation_to_timestamps',),
        'Fenced projector wrapper delegating to get_closest_conversation_to_timestamps.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations.get_closest_fenced_conversation_to_timestamps'],
    )
)
_add(
    CoveredByEntry(
        'database.conversations._unbound_candidate_id',
        ('database.conversations.get_closest_conversation_to_timestamps',),
        'Reassigns unbound after SyncDiscoveredTargetDenied using get_closest_fenced_conversation_to_timestamps.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations._unbound_candidate_id'],
    )
)
_add(
    CoveredByEntry(
        'database.conversations.assign_sync_conversation',
        ('database.conversations.get_closest_conversation_to_timestamps',),
        'Only calls _unbound_candidate_id when SyncDiscoveredTargetDenied triggers unbound fallback.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations.assign_sync_conversation'],
    )
)
_add(DriverEntry('database.sync_capture_clock.has_anchor', base={'uid': UID}))
_add(
    CoveredByEntry(
        'database.sync_capture_clock._anchor_probe',
        ('database.sync_capture_clock.has_anchor',),
        'Builds the one keys-range probe that has_anchor and retained_offsets run themselves.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.sync_capture_clock._anchor_probe'],
    )
)
_add(
    DriverEntry(
        'database.late_upload_receipts.has_deciding_receipt',
        base={'uid': UID, 'record_content_id': 'a' * 64},
        neutrals={'transaction': (None, 'transaction binding only')},
        patchers=(_stub('database.sync_content_documents.collection_name', 'sync_content_ledger'),),
    )
)
_add(
    DriverEntry(
        'database.sync_capture_clock.retained_offsets',
        base={'uid': UID, 'scopes': ['a' * 64, 'b' * 64]},
    )
)
_add(
    DriverEntry(
        'database.sync_bridges.pending_bridge_waiter_ids',
        base={'uid': UID, 'target_id': 'conv-target-1'},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.sync_live_overlap.find_sync_live_overlap_candidates',
        base={
            'user_ref': ref_document(f'users/{UID}'),
            'incoming': {'started_at': T0, 'finished_at': T1, 'client_device_id': 'device-1', 'source': 'omi'},
        },
        neutrals={'diagnostics': (None, 'caller-owned diagnostic sink; no filter, order or projection effect')},
    )
)
_add(
    DriverEntry(
        'database.missing_target_placement_reads.tombstones_created_between',
        base={'uid': UID, 'start': T0, 'end': T1},
    )
)
_add(
    DriverEntry(
        'database.missing_target_placement_reads.rows_created_between',
        base={'uid': UID, 'start': T0, 'end': T1},
    )
)
# Another socket's window (#30358): two single-field ranges that decide where a recording's clocks may stand.
_add(DriverEntry('database.server_batch_audio._rows_ending_after', base={'uid': UID, 'moment': T0.timestamp()}))
_add(
    DriverEntry(
        'database.server_batch_audio._deletion_starts_between',
        base={'uid': UID, 'start': T0.timestamp(), 'end': T1.timestamp()},
    )
)
for _key, _reason in (
    ('_stretch_is_free', 'Compares the rows its two leaf queries return; it builds no query of its own.'),
    ('_other_socket_bounds', 'Calls _stretch_is_free once per moved clock; it builds no query of its own.'),
    ('note_server_batch_audio', 'Point reads and one update, plus _other_socket_bounds for another socket.'),
):
    _add(
        CoveredByEntry(
            f'database.server_batch_audio.{_key}',
            (
                'database.server_batch_audio._rows_ending_after',
                'database.server_batch_audio._deletion_starts_between',
            ),
            _reason,
            expect_observed=False,
            body_digest=BODY_DIGEST[f'database.server_batch_audio.{_key}'],
        )
    )
_add(
    DriverEntry(
        'database.missing_target_placement_reads.rows_touching',
        base={'uid': UID, 'start': T0, 'end': T1},
        domains={'transaction': [None, ref_transaction()]},
    )
)
_add(DriverEntry('database.recording_part_reads.due_reviews', base={'now': T1}))
_add(
    DriverEntry(
        'database.recording_part_reads.deletion_markers',
        base={'uid': UID, 'since': T0, 'transaction': ref_transaction()},
    )
)
_add(
    DriverEntry(
        'database.backlog_release_reads.recordings_started_between',
        base={'uid': UID, 'start': T0, 'end': T1, 'limit': 200},
    )
)
_add(DriverEntry('database.backlog_release_reads.first_recordings', base={'uid': UID, 'limit': 20}))
_add(DriverEntry('database.backlog_release_reads.deletion_markers', base={'uid': UID, 'limit': 2000}))
_add(
    DriverEntry(
        'database.late_rollover_reads.deletions_since',
        base={'uid': UID, 'since': T0},
    )
)
_add(
    DriverEntry(
        'database.recording_speakers.scope_conversation_ids',
        base={'uid': UID, 'scopes': frozenset({'stream:1'})},
    )
)
_add(
    DriverEntry(
        'database.recording_speakers.legacy_recording_conversation_ids',
        base={'uid': UID, 'origin_id': 'origin-1'},
    )
)
_add(DriverEntry('database.conversations.get_conversation_ids', base={'uid': UID}))
_add(
    DriverEntry(
        'database.conversations.get_conversation_photos',
        base={'uid': UID, 'conversation_id': 'conv-1'},
        domains={'include_pixels': [False, True]},
        neutrals={'limit': _LIMIT_OPT},
    )
)
_add(
    DriverEntry(
        'database.conversations.get_conversation_transcripts_by_model', base={'uid': UID, 'conversation_id': 'conv-1'}
    )
)
_add(
    DriverEntry(
        'database.conversations.get_conversations',
        base={'uid': UID},
        domains={'presentation': [False, True]},
        profiles=PHOTO_PROFILES,
        neutrals={
            'limit': _LIMIT,
            'offset': _OFFSET,
            'cursor': _CURSOR,
            'page_envelope': _PAGE_ENVELOPE,
            'cursor_page': _CURSOR_PAGE,
            'complete': (False, 'decode policy for unreadable rows only'),
        },
    )
)
_add(
    DriverEntry(
        'database.conversations.get_conversations_count',
        base={'uid': UID},
        profiles=COUNT_PROFILES,
        domains={
            'hide_home': [False, True],
            'include_recordings': [False, True],
        },
    )
)
_add(
    DriverEntry(
        'database.conversations.get_conversations_finished_after',
        base={'uid': UID, 'status': 'completed', 'finished_after': T0},
        neutrals={'limit': _LIMIT, 'include_hidden': (True, 'result filtering only; same serving query')},
    )
)
_add(DriverEntry('database.conversations.get_conversations_to_migrate', base={'uid': UID, 'target_level': 'level-2'}))
_add(
    DriverEntry(
        'database.conversations.get_conversations_without_photos',
        base={'uid': UID},
        domains={'list_fields_only': [False, True], 'presentation': [False, True]},
        patchers=(
            lambda client: unittest.mock.patch.object(
                importlib.import_module('database.conversations'), 'indexed_list_reads_enabled', return_value=True
            ),
        ),
        profiles=WITHOUT_PHOTOS_PROFILES,
        neutrals={
            'fields': (None, 'select projection only; no filter or order effect'),
            'include_recordings': (False, 'post-read visibility only; same query'),
            'hide_home': (False, 'post-read visibility only; same query'),
            'capture_only': (False, 'post-read visibility only; same query'),
            'show_held': (False, 'post-read visibility only; same query'),
            'metadata_only': (False, 'wrapper decode behavior only; same query'),
            'on_prepared': (None, 'row preparation callback only; same query'),
            'rewind_prepared': (None, 'discard staged compact checkpoints on full replay; same query'),
            'limit': _LIMIT,
            'offset': _OFFSET,
            'budget': _BUDGET,
            'cursor': _CURSOR,
            'page_envelope': _PAGE_ENVELOPE,
            'cursor_page': _CURSOR_PAGE,
            'list_route': (
                None,
                'offset-page bookmark opt-in (SCA-6364); repositions the same query, no filter effect',
            ),
        },
    )
)
_add(
    CoveredByEntry(
        'database.conversations.get_home_hybrid_conversations',
        ('database.conversations.get_conversations_without_photos',),
        'Reads only through get_conversations_without_photos with home_branch recent then tail '
        '(profiles main-list-home-recent and main-list-home-tail).',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations.get_home_hybrid_conversations'],
    )
)
_add(
    DriverEntry(
        'database.home_visibility_index.cutoff',
        base={'uid': UID},
        neutrals={'now': (T0, 'certification clock; compared after the read, never part of the query')},
        # The process memo would answer a repeat run without any read; every run certifies fresh.
        patchers=(
            lambda client: unittest.mock.patch.object(
                importlib.import_module('database.home_visibility_index'),
                '_cutoffs',
                importlib.import_module('database.home_visibility_index')._Cutoffs(),
            ),
            # Before the writer fence cutoff() reads nothing; a fence long past lets it certify.
            lambda client: unittest.mock.patch.dict(
                os.environ, {'OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT': '2020-01-01T00:00:00+00:00'}
            ),
        ),
    )
)
_add(
    CoveredByEntry(
        'database.home_visibility_index._certify',
        ('database.home_visibility_index.cutoff',),
        'The cutoff driver runs certification: one descending created_at probe, limit 1, field mask created_at.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.home_visibility_index._certify'],
    )
)
_add(DriverEntry('database.conversations.get_in_progress_conversation', base={'uid': UID}))
_add(DriverEntry('database.conversations.get_last_completed_conversation', base={'uid': UID}))
_add(DriverEntry('database.conversations.get_processing_conversations', base={'uid': UID}))
_add(
    DriverEntry(
        'database.stale_conversation_recovery.get_stale_recovery_page',
        base={'uid': UID, 'cutoff': T0},
        neutrals={'now': (T1, 'claim clock; does not change serving query')},
    )
)


def _queue_recurring_voice_scrub(client, combo, trial):
    client.queue_results(
        [
            client.snapshot(
                f'users/{UID}',
                {'speaker_recurring_voice_scrub': {'version': 1, 'cursor': 'conv-1', 'ready_at': T0, 'trace_id': '-'}},
            )
        ]
    )


_add(
    DriverEntry(
        'database.recurring_voice_privacy.scrub_transcripts',
        base={'uid': UID},
        neutrals={
            'progress': (None, 'the Scheduler driver witnesses the saved conversation cursor'),
            'expected_job': (None, 'transaction fence only; no query shape change'),
            'one_page': (False, 'limits the number of pages, not the query shape'),
        },
        profiles=(CallerProfile('recurring-optout-transcript-scrub', {}),),
    )
)
_add(
    DriverEntry(
        'database.recurring_voice_privacy.resume_pending_scrubs',
        profiles=(CallerProfile('scheduled-recurring-voice-scrub-resume', {}),),
        setup=_queue_recurring_voice_scrub,
        patchers=(_stub('database.recurring_voice_privacy.scrub_budget_seconds', 15),),
    )
)
_add(
    CoveredByEntry(
        'database.recurring_voice_privacy._resume',
        covered_by=('database.recurring_voice_privacy.resume_pending_scrubs',),
        reason='delegates the conversation page query to scrub_transcripts; the scheduled caller supplies its cursor',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.recurring_voice_privacy._resume'],
    )
)
_add(DriverEntry('database.conversations.iter_all_conversation_photos', base={'uid': UID}))
_add(
    DriverEntry(
        'database.conversations.iter_all_conversations',
        base={'uid': UID},
        domains={'include_discarded': [True, False]},
        neutrals={
            'batch_size': _PAGE,
            'include_recordings': (False, 'post-read visibility only'),
            'on_read': (None, 'post-read links only'),
        },
    )
)
_add(
    DriverEntry(
        'database.conversations.migrate_conversations_level_batch',
        base={'uid': UID, 'conversation_ids': ['conv-1', 'conv-2'], 'target_level': 'level-2'},
        setup=_seed(
            f'users/{UID}/conversations/conv-1',
            {'visibility': 'private', 'data_protection_level': 'standard', 'created_at': T0},
        ),
    )
)
_add(
    CoveredByEntry(
        'database.conversations._migrate_photos_level',
        ('database.conversations.migrate_conversations_level_batch',),
        "One conversation's photos, read once before and once after its row changes level.",
    )
)
_add(DriverEntry('database.conversations.unlock_all_conversations', base={'uid': UID}, domains={'limit': [None, 100]}))

_add(
    DriverEntry(
        'database.daily_summaries.get_daily_summaries',
        base={'uid': UID},
        domains={
            'start_date': [None, '2026-01-01'],
            'end_date': [None, '2026-01-02'],
        },
        neutrals={
            'limit': _LIMIT,
            'offset': _OFFSET,
            'record_filter': (bool, 'post-stream response validation; no server filter/order or index effect'),
            'read_budget': _BUDGET,
        },
    )
)
_add(
    DriverEntry(
        'database.daily_summaries.create_daily_summary',
        base={'uid': UID, 'summary_data': {'id': 'summary-1', 'date': '2026-01-01'}},
        patchers=(
            lambda client: unittest.mock.patch('database.daily_summaries.get_firestore_client', return_value=client),
        ),
    )
)
_add(
    CoveredByEntry(
        'database.daily_summaries.create_daily_summary_if_absent',
        covered_by=('database.daily_summaries.create_daily_summary',),
        reason='The UUID-returning wrapper exercises the transactional date lookup with no existing marker.',
    )
)
_add(
    DriverEntry(
        'database.daily_summaries.get_daily_summary_by_date',
        base={'uid': UID, 'date': '2026-01-01'},
        neutrals={'read_budget': _BUDGET},
    )
)
_add(
    DriverEntry(
        'database.daily_summaries.without_deleted_days',
        base={'uid': UID},
        domains={'summaries': [[{'date': '2026-01-01'}], [{'date': '2026-01-01', 'created_at': T0}]]},
        neutrals={'client': (None, 'defaults to the shared Firestore client')},
    )
)
_add(
    DriverEntry(
        'database.daily_summaries._count_quarantined_day_recordings',
        base={'collection': ref_collection(f'users/{UID}/conversations'), 'start': T0, 'end': T1},
        neutrals={'read_budget': _BUDGET},
    )
)
_add(
    DriverEntry(
        'database.daily_summaries.get_day_recording_count',
        base={'uid': UID, 'start': T0, 'end': T1},
        neutrals={'read_budget': _BUDGET},
    )
)
_add(
    DriverEntry(
        'database.mcp_memory_queries.read_mcp_memory_candidates',
        base={'uid': UID},
        neutrals={'budget': _BUDGET, 'max_candidates': _LIMIT},
        domains={
            'origin': ['memory_items', 'memories'],
            'filters': [
                {},
                {'updated_after': T0},
                {'reviewed': True},
                {'manually_added': True},
                {'categories': ['manual']},
                {'reviewed': False},
                {'categories': ['interesting']},
            ],
        },
    )
)
_add(DriverEntry('database.daily_summaries.get_desktop_daily_usage', base={'uid': UID, 'date': '2026-01-01'}))
_add(DriverEntry('database.daily_summaries.get_summaries_count', base={'uid': UID}))
_add(
    DriverEntry(
        'database.device_pairing_state._has_prior_non_untrusted_conversation',
        base={'user_ref': ref_document(f'users/{UID}')},
    )
)
_add(
    DriverEntry(
        'database.device_pairing_state.get_or_update_device_pairing_state',
        base={'uid': UID, 'device_key': '00:11:22:33:44:55'},
        domains={'mark_paired': [False, True]},
        neutrals={
            'firmware_version': (None, 'device metadata written inside pendant entry; no query effect'),
            'now': (T0, 'timestamp for pairing metadata only; no query effect'),
            'firestore_client': (None, 'default global firestore client used by driver harness'),
        },
    )
)

_add(
    DriverEntry(
        'database.dev_api_key.get_api_key_auth_result',
        base={'api_key': _DEV_KEY},
        patchers=(_stub('database.redis_db.read_cached_dev_api_key_data', _CACHE_MISS),),
    )
)
_add(DriverEntry('database.dev_api_key.get_dev_keys_for_user', base={'user_id': UID}))
_add(DriverEntry('database.dev_api_key.get_dev_keys_for_user_with_repair_info', base={'user_id': UID}))
_add(
    DriverEntry(
        'database.dev_api_key.get_user_and_scopes_by_api_key',
        base={'api_key': _DEV_KEY},
        patchers=(_stub('database.redis_db.read_cached_dev_api_key_data', _CACHE_MISS),),
    )
)
_add(
    CoveredByEntry(
        'database.dev_api_key._get_api_key_auth_result',
        covered_by=(
            'database.dev_api_key.get_api_key_auth_result',
            'database.dev_api_key.get_user_and_scopes_by_api_key',
        ),
        reason='hashed-key lookup shared by the public auth entry points; the revocation fence retries through it',
    )
)
_add(
    DriverEntry(
        'database.dev_api_key.get_user_id_by_api_key',
        base={'api_key': _DEV_KEY},
        patchers=(_stub('database.redis_db.read_cached_dev_api_key_data', _CACHE_MISS),),
    )
)

_add(
    CoveredByEntry(
        'database.durable_queue_age._sample_status_page',
        covered_by=(
            'database.durable_queue_age.publish_all_queue_oldest_ready_ages',
            'database.durable_queue_age.sample_store_wide_oldest_ready_ages',
        ),
        reason='group-scope sampler reached by both wrappers on every call',
    )
)
_add(
    CoveredByEntry(
        'database.durable_queue_age._publish_queue_ages',
        covered_by=('database.durable_queue_age.publish_all_queue_oldest_ready_ages',),
        reason='sample-budget cache wrapper; invalidates metrics before fresh I/O, with scan query shapes unchanged',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.durable_queue_age._publish_queue_ages'],
    )
)
_add(
    DriverEntry(
        'database.durable_queue_age.publish_all_queue_oldest_ready_ages',
        domains={'now': [None, T0], 'finalization_summary': [None, {'jobs': 1}]},
    )
)
_add(
    DriverEntry(
        'database.durable_queue_age.sample_store_wide_oldest_ready_ages',
        domains={'now': [None, T0], 'finalization_summary': [None, {'jobs': 1}]},
    )
)

_add(DriverEntry('database.fair_use.get_fair_use_events', base={'uid': UID}, neutrals={'limit': _LIMIT}))
_add(
    DriverEntry(
        'database.fair_use.get_flagged_users', domains={'stage_filter': [None, 'stage-1']}, neutrals={'limit': _LIMIT}
    )
)
_add(DriverEntry('database.fair_use.get_violation_counts', base={'uid': UID, 'min_score': 0.7}))
_add(
    DriverEntry(
        'database.feedback.list_negative_events', base={'start_at': T0, 'end_at': T1}, neutrals={'limit': _LIMIT}
    )
)
_add(
    DriverEntry(
        'database.focus_sessions.get_focus_sessions',
        base={'uid': UID},
        domains={'date': [None, '2026-01-01']},
        neutrals={
            'limit': _LIMIT,
            'offset': _OFFSET,
            'tz': (ZoneInfo('America/Los_Angeles'), 'user zone; shifts window bounds, not the query shape'),
        },
    )
)
_add(
    DriverEntry(
        'database.focus_sessions.get_focus_stats',
        base={'uid': UID},
        domains={'date': [None, '2026-01-01']},
        neutrals={'tz': (ZoneInfo('America/Los_Angeles'), 'user zone; shifts window bounds, not the query shape')},
    )
)

_add(
    DriverEntry(
        'database.folders.bulk_move_conversations_to_folder',
        base={'uid': UID, 'conversation_ids': ['conv-1', 'conv-2'], 'folder_id': 'folder-1'},
        setup=_seed_folder_move,
    )
)
_add(
    DriverEntry(
        'database.folders.create_folder',
        base={'uid': UID, 'name': 'shape-folder'},
        neutrals={
            'description': (None, 'optional payload field; not filter-affecting'),
            'color': (None, 'optional payload field; not filter-affecting'),
            'icon': (None, 'optional payload field; not filter-affecting'),
        },
    )
)
_add(
    DriverEntry(
        'database.folders.delete_folder',
        base={'uid': UID, 'folder_id': 'folder-1'},
        domains={'move_to_folder_id': [None, 'folder-2']},
        setup=_seed(f'users/{UID}/folders/folder-1', {'name': 'shape-folder', 'deleted': False}),
    )
)
_add(
    DriverEntry(
        'database.folders.get_conversations_in_folder',
        base={'uid': UID, 'folder_id': 'folder-1'},
        domains={'include_discarded': [False, True]},
        neutrals={'limit': _LIMIT, 'offset': _OFFSET},
    )
)
_add(DriverEntry('database.folders.get_folder_by_category_mapping', base={'uid': UID, 'category_mapping': 'cat-1'}))
_add(DriverEntry('database.folders.get_folders', base={'uid': UID}, neutrals={'budget': _BUDGET}))
_add(DriverEntry('database.folders.initialize_system_folders', base={'uid': UID}))
_add(
    DriverEntry(
        'database.folders.move_conversation_to_folder',
        base={'uid': UID, 'conversation_id': 'conv-1', 'folder_id': 'folder-1'},
        setup=_seed_folder_move,
    )
)
_add(DriverEntry('database.folders.update_folder_conversation_count', base={'uid': UID, 'folder_id': 'folder-1'}))


_FOLDER_SELF = _PortRepoArgument(FirestoreFolders)
_PEOPLE_SELF = _PortRepoArgument(FirestorePeople, transaction=True)
_PORT_MUTATION = (None, 'dormant receipt id; point-document IO only, no query filter change')
_PORT_REVISION = (None, 'dormant document revision guard; no query filter change')
_add(
    DriverEntry(
        'database.folders.FirestoreFolders.list_with_budget',
        base={'self': _FOLDER_SELF},
        neutrals={
            'limit': _LIMIT_OPT,
            'cursor': (None, 'opaque keyset cursor; first-page query shape'),
            'budget': _BUDGET,
        },
    )
)
_add(
    DriverEntry(
        'database.folders.FirestoreFolders.create',
        base={'self': _FOLDER_SELF, 'draft': FolderCreate(name='shape-folder')},
        neutrals={'mutation_id': _PORT_MUTATION},
    )
)
_add(
    DriverEntry(
        'database.folders.FirestoreFolders.delete',
        base={'self': _FOLDER_SELF, 'folder_id': 'folder-1'},
        domains={'move_to_folder_id': [None, 'folder-2']},
        neutrals={'expected_revision': _PORT_REVISION, 'mutation_id': _PORT_MUTATION},
        setup=_seed(f'users/{UID}/folders/folder-1', {'name': 'shape-folder', 'deleted': False}),
    )
)
_add(
    DriverEntry(
        'database.folders.FirestoreFolders.conversations_in_folder',
        base={'self': _FOLDER_SELF, 'folder_id': 'folder-1'},
        domains={'include_discarded': [False, True]},
        neutrals={'limit': _LIMIT, 'offset': _OFFSET},
    )
)
_add(
    CoveredByEntry(
        'database.folders.FirestoreFolders._stream',
        covered_by=(
            'database.folders.FirestoreFolders.list_with_budget',
            'database.folders.FirestoreFolders.create',
            'database.folders.FirestoreFolders.conversations_in_folder',
        ),
        reason='repository query terminals reached by the public list/create/conversation readers',
    )
)
_add(
    CoveredByEntry(
        'database.folders.FirestoreFolders._count',
        covered_by=('database.folders.FirestoreFolders.delete',),
        reason='target folder count query reached by the explicit rehome-target delete trial',
    )
)
_add(
    DriverEntry(
        'database.people.FirestorePeople._get_or_create_raw',
        base={'self': _PEOPLE_SELF, 'draft': PersonDraft(id='person-1', name='shape-name')},
        neutrals={
            'mutation_id': _PORT_MUTATION,
            'project': (False, 'learning projection does not change the exact-name People query'),
        },
    )
)

_FRAME_REQUEST_DOC = {
    'request_id': 'req-1',
    'uid': UID,
    'device_id': 'dev-1',
    'account_generation': 1,
    'dedupe_key': 'dedupe-1',
    'created_at': T0,
    'expires_at': T1,
}
_FRAME_LIMIT = (32, 'bounded frame-request window cap; fixed, not filter-affecting')


def _seed_attached_frame_request(client, combo, trial):
    client.documents[f'users/{UID}/frame_requests/req-1'] = {
        **_FRAME_REQUEST_DOC,
        'state': 'uploaded',
        'storage_id': 'store-1',
        'conversation_id': 'conv-1',
    }
    client.documents[f'users/{UID}/conversations/conv-1'] = {'status': 'completed'}


_add(
    DriverEntry(
        'database.frame_requests.attach_frame_request_to_conversation',
        base={
            'uid': UID,
            'request_id': 'req-1',
            'device_id': 'dev-1',
            'account_generation': 1,
            'conversation_id': 'conv-1',
            'permanent_storage_id': 'store-1',
        },
        domains={'now': [None, T0]},
        setup=_seed_attached_frame_request,
    )
)
_add(
    DriverEntry(
        'database.frame_requests.cleanup_ambiguous_frame_upload_pixels',
        base={'uid': UID, 'delete_storage': noop},
        domains={'now': [None, T0], 'report_page': [False, True]},
        neutrals={'limit': _FRAME_LIMIT},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.cleanup_conversation_frame_deletion_outbox',
        base={'uid': UID, 'delete_storage': noop},
        domains={'now': [None, T0], 'report_page': [False, True]},
        neutrals={'limit': _FRAME_LIMIT},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.cleanup_expired_frame_vision_outputs',
        base={'uid': UID},
        domains={'now': [None, T0], 'report_page': [False, True]},
        neutrals={'limit': _FRAME_LIMIT},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.cleanup_frame_request_pixels',
        base={'uid': UID, 'delete_storage': noop},
        domains={'now': [None, T0], 'report_page': [False, True]},
        neutrals={'limit': _FRAME_LIMIT},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.delete_expired_frame_request_metadata',
        base={'uid': UID},
        domains={'now': [None, T0], 'report_page': [False, True]},
        neutrals={'limit': _FRAME_LIMIT},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.delete_frame_requests_for_conversation',
        base={'uid': UID, 'conversation_id': 'conv-1'},
        neutrals={'batch_size': _PAGE},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.enqueue_frame_request',
        base={'uid': UID, 'device_id': 'dev-1', 'dedupe_key': 'dedupe-1'},
        domains={
            'conversation_id': [None, 'conv-1'],
            'screenshot_id': [None, 'shot-1'],
            'requested_ttl_seconds': [None, 60],
            'device_retention_seconds': [None, 60],
            'now': [None, T0],
        },
        neutrals={'account_generation': (1, 'generation stamp; payload value, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_all_frame_deletion_outbox_storage_ids',
        base={'uid': UID},
        neutrals={'page_size': _PAGE, 'max_pages': (5, 'page bound; fixed small, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_all_frame_request_storage_ids',
        base={'uid': UID},
        domains={'conversation_id': [None, 'conv-1']},
        neutrals={'page_size': _PAGE, 'max_pages': (5, 'page bound; fixed small, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_all_frame_upload_orphan_storage_ids',
        base={'uid': UID},
        neutrals={'page_size': _PAGE, 'max_pages': (5, 'page bound; fixed small, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_attached_frame_requests',
        base={'uid': UID, 'conversation_id': 'conv-1'},
        neutrals={'limit': (2, 'attached keyframe bound is capped at 2; fixed, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_frame_request_storage_ids',
        base={'uid': UID},
        domains={'conversation_id': [None, 'conv-1']},
        neutrals={'limit': (500, 'page bound; fixed, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_pending_frame_requests',
        base={'uid': UID, 'device_id': 'dev-1', 'account_generation': 1},
        domains={'now': [None, T0]},
        neutrals={'limit': _FRAME_LIMIT, 'cleanup_storage': (None, 'optional storage callback; not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.list_recoverable_frame_requests',
        base={'uid': UID, 'device_id': 'dev-1', 'account_generation': 1},
        domains={'now': [None, T0]},
        neutrals={'limit': _FRAME_LIMIT},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.prune_expired_frame_requests',
        base={'uid': UID},
        domains={'account_generation': [None, 1], 'now': [None, T0]},
        neutrals={'limit': _FRAME_LIMIT, 'cleanup_storage': (None, 'optional storage callback; not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.frame_requests.transition_frame_request',
        base={
            'uid': UID,
            'request_id': 'req-1',
            'next_state': FrameRequestState.uploaded,
            'device_id': 'dev-1',
            'account_generation': 1,
        },
        domains={'now': [None, T0]},
        neutrals={
            'storage_id': ('store-1', 'transition payload field; not a query filter'),
            'byte_count': (100, 'byte limit payload field; not a query filter'),
            'content_type': ('image/png', 'transition payload field; not a query filter'),
            'terminal_reason': (None, 'uploaded transition carries no terminal reason'),
            'cleanup_storage': (None, 'optional storage callback; not filter-affecting'),
        },
        setup=_seed(f'users/{UID}/frame_requests/req-1', {**_FRAME_REQUEST_DOC, 'state': 'claimed'}),
    )
)

_GOAL_DOC = {
    'id': 'goal-1',
    'goal_id': 'goal-1',
    'title': 'shape-goal',
    'desired_outcome': 'shape-outcome',
    'status': 'focused',
    'source': 'user',
    'created_at': T0,
    'updated_at': T0,
    'goal_type': 'habit',
    'target_value': 1.0,
    'current_value': 0.0,
    'min_value': 0.0,
    'max_value': 1.0,
    'is_active': True,
    'account_generation': 0,
}

_add(
    DriverEntry(
        'database.goals.focus_goal',
        base={'uid': UID, 'goal_id': 'goal-1', 'idempotency_key': 'key-1', 'account_generation': 0},
        domains={'replacement_goal_id': [None, 'goal-2'], 'focus_rank': [None, 1]},
        neutrals={'focus_cap': (3, 'payload cap; not filter-affecting')},
        setup=_seed(f'users/{UID}/goals/goal-1', _GOAL_DOC),
    )
)
_add(
    DriverEntry(
        'database.goals.get_all_goals',
        base={'uid': UID},
        domains={'include_inactive': [False, True], 'limit': [None, 50]},
    )
)
_add(DriverEntry('database.goals.get_goal_history', base={'uid': UID, 'goal_id': 'goal-1'}, neutrals={'days': _DAYS}))
_add(DriverEntry('database.goals.get_user_goal', base={'uid': UID}))
_add(
    DriverEntry(
        'utils.summary_context.composer_context_io.goals',
        base={'uid': UID},
        neutrals={
            'budget': (
                ListReadBudget(deadline_monotonic=8.0, max_documents=160, clock=lambda: 0.0, strict_documents=True),
                'composer context deadline/read allowance; caps RPC/window, not the active-goal filter',
            ),
        },
    )
)
_add(
    DriverEntry(
        'database.goals.get_user_goals',
        base={'uid': UID},
        neutrals={'limit': (3, 'goal cap; fixed, not filter-affecting')},
    )
)
_add(
    DriverEntry(
        'database.goals.list_goal_progress_events', base={'uid': UID, 'goal_id': 'goal-1'}, neutrals={'limit': _LIMIT}
    )
)
_add(
    DriverEntry(
        'database.goals.transition_goal_lifecycle',
        base={'uid': UID, 'goal_id': 'goal-1', 'idempotency_key': 'key-1', 'account_generation': 0},
        domains={
            'status': [GoalStatus.paused, GoalStatus.achieved, GoalStatus.abandoned],
            'relationship_disposition': [GoalRelationshipDisposition.retain, GoalRelationshipDisposition.detach],
        },
        setup=_seed(f'users/{UID}/goals/goal-1', _GOAL_DOC),
    )
)

_add(DriverEntry('database.import_jobs.get_import_jobs', base={'uid': UID}, neutrals={'limit': _LIMIT}))
_add(DriverEntry('database.import_jobs.list_active_import_jobs', neutrals={'limit': _LIMIT}))

_add(
    CoveredByEntry(
        'database.knowledge_graph._load_active_memory_graph_assertions',
        covered_by=(
            'database.knowledge_graph.get_active_memory_graph_assertions',
            'database.knowledge_graph.get_knowledge_graph',
        ),
        reason='assertion loader observed inside both listed consumers',
    )
)
for _fn in (
    'delete_knowledge_graph',
    'get_active_memory_graph_assertions',
    'get_knowledge_edges',
    'get_knowledge_graph',
    'get_knowledge_nodes',
    'has_stored_memory_graph_assertions',
):
    _entry = DriverEntry(f'database.knowledge_graph.{_fn}', base={'uid': UID})
    if _fn in ('get_knowledge_edges', 'get_knowledge_nodes'):
        _entry.neutrals['limit'] = (100, 'graph bound; fixed, not filter-affecting')
        _entry.neutrals['budget'] = _BUDGET
    if _fn == 'get_knowledge_nodes':
        _entry.neutrals['node_cache'] = (None, 'output cache only')
    _add(_entry)
_add(DriverEntry('database.knowledge_graph.find_node_by_label_or_alias', base={'uid': UID, 'label': 'shape-label'}))
_add(
    DriverEntry(
        'database.knowledge_graph.prune_memory_citations_from_kg', base={'uid': UID, 'memory_ids': ['mem-1', 'mem-2']}
    )
)
_add(
    CoveredByEntry(
        'database.knowledge_graph._citation_nodes',
        covered_by=('database.knowledge_graph.prune_memory_citations_from_kg',),
        reason='The prune driver exercises the native reverse-citation query before global orphan cleanup.',
    )
)
_add(
    DriverEntry(
        'database.knowledge_graph.upsert_knowledge_node', base={'uid': UID, 'node_data': {'label': 'shape-node'}}
    )
)

_add(DriverEntry('database.llm_usage.get_global_top_features', neutrals={'days': _DAYS, 'limit': (3, 'top-n; fixed')}))
_add(DriverEntry('database.llm_usage.get_plan_usage_report', base={'uid': UID}, neutrals={'days': _DAYS}))
_add(
    DriverEntry(
        'database.llm_usage.get_total_llm_cost',
        base={'uid': UID},
        neutrals={'bucket': ('desktop_chat', 'document field key; not a query filter')},
    )
)

_add(
    DriverEntry(
        'database.mcp_api_key.get_api_key_auth_result',
        base={'api_key': _MCP_KEY},
        patchers=(_stub('database.redis_db.read_cached_mcp_api_key_auth_context', _CACHE_MISS),),
    )
)
_add(DriverEntry('database.mcp_api_key.get_mcp_keys_for_user', base={'user_id': UID}))
_add(
    DriverEntry(
        'database.mcp_api_key.get_mcp_keys_for_user_with_repair_info',
        base={'user_id': UID},
        neutrals={
            'include_expired_unclaimed': (False, 'in-memory expired unclaimed filter; not a query filter'),
            'expired_key_ids': (None, 'output list for expired key IDs; not a query filter'),
        },
    )
)
_add(DriverEntry('database.mcp_api_key.retire_superseded_app_keys', base={'user_id': UID, 'active_key_id': 'key-1'}))
_add(
    DriverEntry(
        'database.mcp_api_key.get_user_and_scopes_by_api_key',
        base={'api_key': _MCP_KEY},
        patchers=(_stub('database.redis_db.read_cached_mcp_api_key_auth_context', _CACHE_MISS),),
    )
)
_add(
    DriverEntry(
        'database.mcp_api_key.get_user_id_by_api_key',
        base={'api_key': _MCP_KEY},
        patchers=(_stub('database.redis_db.read_cached_mcp_api_key_auth_context', _CACHE_MISS),),
    )
)
_add(
    DriverEntry(
        'database.mcp_api_key._get_api_key_auth_result',
        base={'hashed_key': 'a' * 64},
        domains={'cache_available': [True, False]},
        patchers=(_stub('database.redis_db.read_cached_mcp_api_key_auth_context', _CACHE_MISS),),
    )
)
_add(
    CoveredByEntry(
        'database.mcp_auth_read.mcp_auth_stream',
        covered_by=(
            'database.mcp_api_key.get_api_key_auth_result',
            'database.mcp_api_key.get_user_and_scopes_by_api_key',
            'database.mcp_api_key.get_user_id_by_api_key',
        ),
        reason='generic stream helper observed inside all three querying consumers',
    )
)
_add(
    CoveredByEntry(
        'database.mcp_conversation_pages._checked_cards',
        covered_by=(
            'database.mcp_conversation_pages.get_mcp_conversation_cards',
            'database.mcp_conversation_pages.get_mcp_conversation_cards_page',
            'database.mcp_conversation_pages.get_mcp_conversation_ingest_page',
        ),
        reason='Consumes each projected MCP card stream while checking owner-scoped visibility in batches.',
    )
)
_add(
    DriverEntry(
        'database.mcp_conversation_pages.get_mcp_conversation_cards',
        base={'uid': UID},
        domains={
            'start_date': [None, T0],
            'end_date': [None, T1],
            'categories': [None, ['one'], ['one', 'two']],
            'extra_field_paths': [None, ('created_at',)],
        },
        neutrals={
            'limit': _LIMIT,
            'offset': _OFFSET,
            'budget': _BUDGET,
            'marker_timeout_limit': (None, 'optional marker RPC timeout; no query filter effect'),
            'hide_home': (False, 'python list predicate; no query effect'),
            'kind': (None, 'python list predicate; no query effect'),
        },
    )
)
_add(
    DriverEntry(
        'database.mcp_conversation_pages.get_mcp_conversation_cards_page',
        base={'uid': UID},
        domains={
            'after': [None, (T0, 'doc-1')],
            'start_date': [None, T0],
            'end_date': [None, T1],
            'categories': [None, ['one'], ['one', 'two']],
            'extra_field_paths': [None, ('created_at',)],
        },
        neutrals={
            'limit': _LIMIT,
            'budget': _BUDGET,
            'marker_timeout_limit': (None, 'optional marker RPC timeout; no query filter effect'),
            'hide_home': (False, 'python list predicate; no query effect'),
            'kind': (None, 'python list predicate; no query effect'),
        },
    )
)
_add(
    DriverEntry(
        'database.mcp_conversation_pages.get_mcp_conversation_ingest_page',
        base={'uid': UID, 'ingested_since': T0, 'query_started': T1},
        domains={'after': [None, (T0, 'doc-1')]},
        neutrals={
            'limit': _LIMIT,
            'budget': _BUDGET,
            'pin': (None, 'watermark state; no filter effect'),
            'hide_home': (False, 'python list predicate; no query effect'),
            'kind': (None, 'python list predicate; no query effect'),
        },
    )
)
_add(DriverEntry('database.mcp_oauth.list_user_grants', base={'uid': UID}))
_MCP_NOOP_CACHE = (_redis_noop('database.mcp_token_cache.invalidate_grant'),)
_MCP_GRANT_DOC = {'uid': UID, 'client_id': 'client-1', 'resource': 'res-1', 'scopes': []}


def _seed_delete_user_oauth_credentials(client, combo, trial):
    """Trial 0 keeps the empty path; trial 1 exercises the per-grant deletes.

    A queued grant makes ``delete_user_oauth_credentials`` walk every grant and
    issue the per-grant ``mcp_oauth_access_tokens`` / ``mcp_oauth_refresh_tokens``
    queries (inside ``revoke_grant`` and its own loop) plus the final grant
    document delete; the token streams consume the remaining empty queues.
    """
    if trial == 0:
        return
    client.queue_results([client.snapshot('mcp_oauth_grants/grant-1', dict(_MCP_GRANT_DOC))])
    client.queue_results([])
    client.queue_results([])
    client.queue_results([])
    client.queue_results([])


def _seed_mcp_refresh_replay(client, combo, trial):
    hash_secret = importlib.import_module('database.mcp_oauth').hash_secret
    client.documents[f'mcp_oauth_grants/grant-1'] = dict(_MCP_GRANT_DOC)
    client.documents[f'mcp_oauth_refresh_tokens/{hash_secret("token-1")}'] = {
        'client_id': 'client-1',
        'resource': 'res-1',
        'grant_id': 'grant-1',
        'scopes': [],
        'used_at': T0 - timedelta(minutes=10),
        'expires_at': T1,
    }


_add(
    DriverEntry(
        'database.mcp_oauth.delete_user_oauth_credentials',
        base={'uid': UID},
        setup=_seed_delete_user_oauth_credentials,
        patchers=_MCP_NOOP_CACHE,
        trials=2,
    )
)
_add(
    DriverEntry(
        'database.mcp_oauth.revoke_grant',
        base={'grant_id': 'grant-1'},
        domains={'replay_detected': [False, True]},
        patchers=_MCP_NOOP_CACHE,
    )
)
_add(
    DriverEntry(
        'database.mcp_oauth.revoke_user_grant',
        base={'uid': UID, 'grant_id': 'grant-1'},
        setup=_seed('mcp_oauth_grants/grant-1', _MCP_GRANT_DOC),
        patchers=_MCP_NOOP_CACHE,
    )
)
_add(
    DriverEntry(
        'database.mcp_oauth.rotate_refresh_token',
        base={'refresh_token': 'token-1', 'client_id': 'client-1', 'resource': 'res-1'},
        domains={'scope': [None, 'scope-1']},
        neutrals={'on_outcome': _NOOP},
        setup=_seed_mcp_refresh_replay,
        patchers=_MCP_NOOP_CACHE,
    )
)

_add(
    CoveredByEntry(
        'database.memories._aggregation_count',
        covered_by=('database.memories.count_memories_created',),
        reason='count aggregation helper; driven via count_memories_created populated trials',
    )
)
_add(
    CoveredByEntry(
        'database.memories._historical_scan_page',
        covered_by=(
            'database.memories.scan_memories_created_at_page',
            'database.memories.scan_memories_updated_at_page',
        ),
        reason='keyset scan body reached by both public scan wrappers',
    )
)
_add(
    CoveredByEntry(
        'database.memories._id_union',
        covered_by=('database.memories.count_memories_created',),
        reason='union path only runs when both stores have rows; populated trial exercises it',
    )
)
_add(
    CoveredByEntry(
        'database.memories._query_has_any',
        covered_by=('database.memories.count_memories_created',),
        reason='existence probe run for both stores on every count driver call',
    )
)


def _memory_window_bookmark(client, combo, trial):
    if combo.get('cursor') == 'valid':
        combo['cursor'] = encode_memory_window_cursor(
            T0, 'mem-1', memory_window_scope({'uid': UID, 'order': combo['order_field']})
        )


_add(
    DriverEntry(
        'database.memories._stream_memory_list_index_window',
        base={'memories_ref': ref_collection(f'users/{UID}/memories')},
        domains={
            'uid': [None, UID],
            'order_field': ['updated_at', 'created_at'],
            'cursor': [None, '', 'invalid', 'valid'],
            'full_documents': [False, True],
        },
        neutrals={
            'candidate_limit': _LIMIT,
            'budget': _BUDGET,
            'cursor_snapshot': (None, 'legacy snapshot seeks covered by list consumer'),
        },
        setup=_memory_window_bookmark,
        patchers=(
            _stub('config.firestore_read_levers.lever_enabled', True),
            lambda client: unittest.mock.patch(
                'utils.memory.index_window_cursor.time.time', return_value=int(T0.timestamp())
            ),
            lambda client: unittest.mock.patch.dict('os.environ', {'MEMORY_V3_CURSOR_SECRET': 'shape-memory-window'}),
        ),
    )
)
_add(
    DriverEntry(
        'database.memories.scan_memory_list_index_window',
        base={'uid': UID},
        domains={'order_field': ['updated_at', 'created_at'], 'cursor': [None, '', 'invalid', 'valid']},
        neutrals={'limit': _LIMIT, 'budget': _BUDGET},
        setup=_memory_window_bookmark,
        patchers=(
            _stub('config.firestore_read_levers.lever_enabled', True),
            lambda client: unittest.mock.patch(
                'utils.memory.index_window_cursor.time.time', return_value=int(T0.timestamp())
            ),
            lambda client: unittest.mock.patch.dict('os.environ', {'MEMORY_V3_CURSOR_SECRET': 'shape-memory-window'}),
        ),
    )
)
_add(DriverEntry('database.memories.count_default_visible_memories', base={'uid': UID}))


def _seed_memories_stores(client, combo, trial):
    canonical_path = f'users/{UID}/memory_items/item-1'
    legacy_path = f'users/{UID}/memories/mem-1'
    if trial == 0:
        return
    if trial == 1:
        client.queue_results([client.snapshot(canonical_path, {'id': 'item-1'})])
        client.queue_results([])
        return
    if trial == 2:
        client.queue_results([])
        client.queue_results([client.snapshot(legacy_path, {'id': 'mem-1'})])
        return
    client.queue_results([client.snapshot(canonical_path, {'id': 'item-1'})])
    client.queue_results([client.snapshot(legacy_path, {'id': 'mem-1'})])
    client.queue_results([client.snapshot(canonical_path, {'id': 'item-1'})])
    client.queue_results([client.snapshot(legacy_path, {'id': 'mem-1'})])


_add(
    DriverEntry(
        'database.memories.count_memories_created',
        base={'uid': UID, 'start_date': T0, 'end_date': T1},
        setup=_seed_memories_stores,
        trials=4,
    )
)
_add(DriverEntry('database.memories.delete_all_memories', base={'uid': UID}))
_add(DriverEntry('database.memories.delete_memories', base={'uid': UID}))
_add(
    DriverEntry(
        'database.memories.get_memories',
        base={'uid': UID},
        neutrals={'limit': _LIMIT, 'offset': _OFFSET},
        profiles=(
            CallerProfile(
                'legacy-scoring',
                {
                    'categories': [[]],
                    'start_date': [None],
                    'end_date': [None],
                    'include_invalidated': [False],
                    'sort': ['scoring_desc'],
                },
            ),
            CallerProfile(
                'exploratory-updated-sorts',
                {
                    'categories': [[]],
                    'start_date': [None],
                    'end_date': [None],
                    'include_invalidated': [False],
                    'sort': ['updated_desc', 'updated_at_desc', 'updated_or_created_desc'],
                },
                serving=False,
            ),
        ),
    )
)
_add(DriverEntry('database.memories.get_memories_to_migrate', base={'uid': UID, 'target_level': 'level-2'}))
_add(DriverEntry('database.memories.get_memory_ids', base={'uid': UID}))
_add(
    DriverEntry(
        'database.memories.get_memory_ids_for_conversation',
        base={'uid': UID, 'conversation_id': 'conv-1'},
        neutrals={'budget': _BUDGET, 'limit': (101, 'citation count only, same filters')},
    )
)
_add(
    DriverEntry(
        'database.memories.linked_conversation_ids',
        base={'uid': UID, 'conversation_ids': {'conv-1'}, 'transaction': ref_transaction()},
    )
)
_add(
    DriverEntry(
        'database.memories.get_non_filtered_memories', base={'uid': UID}, neutrals={'limit': _LIMIT, 'offset': _OFFSET}
    )
)
_add(
    DriverEntry(
        'database.memories.get_user_public_memories', base={'uid': UID}, neutrals={'limit': _LIMIT, 'offset': _OFFSET}
    )
)


def _queue_hidden_memory_index_page(client, combo, trial):
    # A full hidden prefix forces the new snapshot-cursor suffix query.
    client.queue_results(
        [
            client.snapshot(
                f'users/{UID}/memories/hidden-{index}',
                {
                    'created_at': T0,
                    'updated_at': T0,
                    'user_review': False,
                },
            )
            for index in range(50)
        ]
    )
    client.queue_results([])
    client.queue_results([])


_add(
    DriverEntry(
        'database.memories.list_memory_updated_or_created_index',
        base={'uid': UID},
        setup=_queue_hidden_memory_index_page,
        neutrals={
            'limit': _LIMIT,
            'offset': _OFFSET,
            'budget': _BUDGET,
            'index_state': (
                MemoryListIndexState(UID),
                'per-operation metadata reuse; same prefix/snapshot-suffix shapes, fresh per trial',
            ),
        },
        profiles=(
            CallerProfile(
                'historical-dual-window',
                {
                    'categories': [[]],
                    'start_date': [None],
                    'end_date': [None],
                    'include_invalidated': [False],
                },
            ),
        ),
    )
)
_add(
    DriverEntry(
        'database.action_item_completion_backfill.backfill_completion_page',
        base={'uid': UID},
        domains={'cursor': [None, 'previous-task']},
        neutrals={'limit': _LIMIT, 'apply': (False, 'operator dry-run; same read query as apply')},
    )
)
_add(
    DriverEntry(
        'database.memories.migrate_memories',
        base={'prev_uid': 'old-user', 'new_uid': UID},
        domains={'app_id': [None, 'app-1']},
    )
)
_add(DriverEntry('database.memories.recent_search_memories', base={'uid': UID}, neutrals={'budget': _BUDGET}))
_add(
    DriverEntry(
        'database.memories.scan_memories_created_at_page',
        base={'uid': UID},
        domains={'start_after': [None, (T0, 'doc-1')]},
        neutrals={'limit': _LIMIT, 'budget': _BUDGET},
    )
)
_add(
    DriverEntry(
        'database.memories.scan_memories_updated_at_page',
        base={'uid': UID},
        domains={'start_after': [None, (T0, 'doc-1')]},
        neutrals={'limit': _LIMIT, 'budget': _BUDGET},
    )
)
_add(DriverEntry('database.memories.unlock_all_memories', base={'uid': UID}, domains={'limit': [None, 100]}))

_add(
    DriverEntry(
        'database.memory_apply_store.cleanup_expired_memory_deletion_receipts',
        base={'uid': UID},
        domains={'now': [None, T0]},
        neutrals={'limit': (128, 'receipt page bound; fixed')},
    )
)
_add(
    CoveredByEntry(
        'database.memory_ledger._iter_collection_documents',
        covered_by=(
            'database.memory_ledger.finalize_canonical_privacy_tombstones',
            'database.memory_ledger.purge_canonical_privacy_history_for_memories',
            'database.memory_ledger.purge_source_replacement_receipts_for_memories',
            'database.review_queue.purge_stale_review_conflicts_for_memories',
        ),
        reason='collection walker observed inside all four listed consumers',
    )
)
_add(
    DriverEntry(
        'database.memory_ledger.finalize_canonical_privacy_tombstones',
        base={'uid': UID, 'memory_ids': ['mem-1', 'mem-2']},
        domains={'preserve_source_replacement_receipts': [False, True]},
        neutrals={
            'revalidate_gate': (False, 'authority check only; no query shape change'),
            'gate_kind': ('explicit_memory_deletion', 'authority identity; no query filter'),
        },
    )
)
_add(
    DriverEntry(
        'database.memory_ledger.purge_canonical_privacy_history_for_memories',
        base={'uid': UID, 'memory_ids': ['mem-1', 'mem-2']},
        domains={'preserve_source_replacement_receipts': [False, True]},
        neutrals={
            'revalidate_gate': (False, 'authority check only; no query shape change'),
            'gate_kind': ('explicit_memory_deletion', 'authority identity; no query filter'),
        },
    )
)
_add(
    DriverEntry(
        'database.memory_ledger.purge_legacy_memory_commits_for_memories',
        base={'uid': UID, 'memory_ids': ['mem-1', 'mem-2']},
    )
)
_add(
    DriverEntry(
        'database.memory_ledger.purge_source_replacement_receipts_for_memories',
        base={'uid': UID, 'memory_ids': ['mem-1', 'mem-2']},
        neutrals={
            'revalidate_gate': (False, 'authority check only; no query shape change'),
            'gate_kind': ('explicit_memory_deletion', 'authority identity; no query filter'),
        },
    )
)
_add(
    DriverEntry(
        'database.memory_ledger.replay_to',
        base={'uid': UID},
        domains={'commit_time': [None, T0], 'valid_time': [None, T0]},
    )
)

_add(
    DriverEntry(
        'database.memory_outbox_worker.lease_canonical_memory_outbox_events',
        base={'uid': UID, 'worker_id': 'worker-1'},
        domains={'now': [None, T0]},
        neutrals={
            'limit': (25, 'lease bound; fixed'),
            'scan_limit': (100, 'scan bound; fixed'),
            'lease_seconds': (300, 'lease ttl; payload, not filter-affecting'),
        },
    )
)
_add(
    DriverEntry(
        'database.memory_outbox_worker.run_canonical_memory_outbox_worker_tick',
        base={
            'uid': UID,
            'config': CanonicalMemoryOutboxWorkerConfig(worker_id='worker-1'),
            'side_effects': CanonicalMemoryOutboxSideEffects(
                projection_upsert=lambda *a, **k: True,
                projection_delete=lambda *a, **k: True,
                vector_upsert=lambda *a, **k: True,
                vector_delete=lambda *a, **k: True,
            ),
        },
        domains={
            'now': [None, T0],
            'candidate': [None, ExactCandidate(event_id='evt-1', expired=False, clock=lambda: T0, guard=noop)],
        },
    )
)
_add(
    DriverEntry(
        'database.memory_vector_repair_outbox_worker.lease_vector_repair_purge_outbox_records',
        base={'uid': UID, 'worker_id': 'worker-1'},
        neutrals={'limit': (25, 'lease bound; fixed'), 'lease_seconds': (300, 'lease ttl; payload')},
        profiles=(CallerProfile('unwired-vector-repair-pending-and-expired', {'now': [None, T0]}, serving=False),),
    )
)
_add(
    DriverEntry(
        'database.memory_vector_repair_outbox_worker.run_vector_repair_outbox_worker_tick',
        base={
            'uid': UID,
            'config': VectorRepairOutboxWorkerTickConfig(enabled=True, worker_id='worker-1'),
            'authoritative_item_loader': noop,
            'vector_deleter': noop,
            'vector_repairer': noop,
        },
        profiles=(CallerProfile('unwired-vector-repair-pending-and-expired', {'now': [None, T0]}, serving=False),),
        neutrals={
            'telemetry_emitter': (None, 'optional telemetry callback; not filter-affecting'),
            'telemetry_config': (None, 'optional telemetry config; not filter-affecting'),
            'backlog': (None, 'optional backlog hint; not filter-affecting'),
            'duration_ms': (None, 'optional duration budget; not filter-affecting'),
        },
    )
)

_add(
    CoveredByEntry(
        'database.notifications._get_users_in_timezones',
        covered_by=(
            'database.notifications.get_users_id_in_timezones',
            'database.notifications.get_users_token_in_timezones',
        ),
        reason='timezone query helper observed inside both listed consumers',
    )
)


def _seed_daily_summary_recipient(client, combo, trial):
    """Queue a due owner; tokens are now resolved after generation guards."""
    client.queue_results([client.snapshot(f'users/{UID}', {'fcm_token': 'legacy-1'})])


def _seed_notification_recipient_with_tokens(client, combo, trial):
    _seed_daily_summary_recipient(client, combo, trial)
    client.queue_results([])


_add(
    DriverEntry(
        'database.notifications.get_all_tokens',
        base={'uid': UID},
        domains={'user_document_loaded': [False, True], 'legacy_token': [None, 'legacy-1']},
    )
)
_add(DriverEntry('database.notifications.get_newest_conversation', base={'uid': UID}))
_add(DriverEntry('database.notifications.get_paid_plan_users', base={'limit': 20000}))
_add(
    DriverEntry(
        'database.notifications.get_conversations_from',
        base={'uid': UID, 'limit': 100},
        domains={'since': [None, datetime(2026, 12, 1, tzinfo=timezone.utc)]},
    )
)
_add(
    DriverEntry(
        'database.notifications.iter_conversations_seen',
        base={
            'uid': UID,
            'since': datetime(2026, 12, 1, tzinfo=timezone.utc),
            'until': datetime(2026, 12, 2, tzinfo=timezone.utc),
            'limit': 100,
        },
    )
)
_add(
    DriverEntry(
        'database.notifications.capture_since',
        base={
            'uid': UID,
            'silent_since': datetime(2026, 11, 29, tzinfo=timezone.utc),
            'day_ago': datetime(2026, 11, 30, tzinfo=timezone.utc),
            'now': datetime(2026, 12, 1, tzinfo=timezone.utc),
        },
        patchers=(_stub('utils.sync.stage.current_stage', 'prod'),),
    )
)
_add(
    DriverEntry(
        'database.skip_day_silence_push.get_pendant_rows',
        base={
            'source': 'omi',
            'since': datetime(2026, 12, 1, tzinfo=timezone.utc),
            'until': datetime(2026, 12, 2, tzinfo=timezone.utc),
            'limit': 5000,
        },
    )
)
_add(
    DriverEntry(
        'database.wear_reactivation.get_accounts_page',
        base={'limit': 1000},
        domains={'after_uid': [None, UID]},
    )
)
_add(DriverEntry('database.wear_reactivation.get_pendant_history', base={'uid': UID, 'rows': 5}))
_add(DriverEntry('database.summary_ready_push.get_first_conversations', base={'uid': UID, 'limit': 100}))
_add(DriverEntry('database.summary_ready_push.has_fresh_summary', base={'uid': UID, 'since': 1764950400.0}))
_add(
    DriverEntry(
        'database.summary_ready_push.get_recent_signups',
        base={'since': datetime(2026, 11, 10, tzinfo=timezone.utc), 'limit': 20000},
    )
)
_add(
    DriverEntry(
        'database.notifications.get_users_for_daily_summary_indexed',
        base={'timezones': ['UTC'], 'target_local_hour': 7},
        setup=_seed_daily_summary_recipient,
    )
)
_add(
    DriverEntry(
        'database.notifications.get_daily_summary_recipients_page',
        base={'timezones': ['UTC'], 'target_local_hour': 7, 'start_uid': None, 'limit': 200},
        domains={'start_uid': [None, UID]},
        setup=_seed_daily_summary_recipient,
    )
)
_add(
    DriverEntry(
        'database.notifications.get_users_id_in_timezones',
        base={'timezones': ['UTC']},
        setup=_seed_notification_recipient_with_tokens,
    )
)
_add(
    DriverEntry(
        'database.notifications.get_users_token_in_timezones',
        base={'timezones': ['UTC']},
        setup=_seed_notification_recipient_with_tokens,
    )
)
_add(
    DriverEntry(
        'database.notifications.remove_bulk_tokens',
        base={'refused': {'token-1': 'NOT_FOUND', 'token-2': 'NOT_FOUND'}},
    )
)
_add(DriverEntry('database.notifications.remove_invalid_token', base={'token': 'token-1'}))
_add(DriverEntry('database.notifications.remove_token', base={'uid': UID, 'token': 'token-1'}))
_add(
    DriverEntry(
        'database.notifications.save_token',
        base={'uid': UID, 'data': {'fcm_token': 'token-1', 'device_key': 'dev-1'}},
        setup=_seed(f'users/{UID}', {'fcm_token': 'legacy-1'}),
    )
)

_add(DriverEntry('database.phone_calls.get_phone_number_by_number', base={'uid': UID, 'phone_number': '+15550101'}))
_add(DriverEntry('database.phone_calls.get_phone_numbers', base={'uid': UID}))
_add(DriverEntry('database.phone_calls.get_primary_phone_number', base={'uid': UID}))
_add(
    DriverEntry(
        'database.recurrence_inbox.list_pending_recurrence_receipts',
        base={'uid': UID, 'account_generation': 1},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    CoveredByEntry(
        'database.review_queue._purge_correction_history_for_memories',
        covered_by=('database.review_queue.purge_stale_review_conflicts_for_memories',),
        reason='correction-history purge reached by the public purge driver',
    )
)
_add(
    DriverEntry(
        'database.review_queue.list_review_conflicts',
        base={'uid': UID},
        domains={'status': ['pending', 'resolved']},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.review_queue.expire_review_conflicts',
        base={'uid': UID, 'created_before': T0},
        profiles=(CallerProfile('operator-review-expiration', {'dry_run': [True, False]}, serving=False),),
    )
)
_add(
    DriverEntry(
        'database.review_queue.purge_stale_review_conflicts_for_memories',
        base={'uid': UID, 'memory_ids': ['mem-1', 'mem-2']},
        neutrals={
            'revalidate_gate': (False, 'authority check only; no query shape change'),
            'gate_kind': ('explicit_memory_deletion', 'authority identity; no query filter'),
            'reason': ('source_memory_deleted', 'purge payload value; not a query filter'),
        },
        domains={
            'include_legacy_commits': [False, True],
            'preserve_source_replacement_receipts': [False, True],
            'keep_live': [False, True],
        },
    )
)
_add(
    DriverEntry(
        'database.review_queue.resolve_expired_review_conflicts',
        base={'uid': UID},
        domains={'now': [None, T0], 'current_veracity_by_fact': [None, {'fact-1': 0.5}]},
        neutrals={'limit': _LIMIT},
    )
)

_add(
    DriverEntry(
        'database.screen_activity.get_screen_activity',
        base={'uid': UID},
        domains={'start_date': [None, T0], 'end_date': [None, T1], 'app_filter': [None, 'app-1']},
        neutrals={'limit': (500, 'page bound; fixed')},
    )
)
_add(DriverEntry('database.screen_activity.get_screen_activity_ids', base={'uid': UID}))
_add(
    DriverEntry(
        'database.screen_activity.get_screen_activity_page',
        base={'uid': UID},
        domains={
            'start_date': [None, T0],
            'end_date': [None, T1],
            'app_filter': [None, 'app-1'],
            'after': [None, ('2026-01-01T00:00:00+00:00', 'doc-1')],
        },
        neutrals={'limit': (500, 'page bound; fixed')},
    )
)
_add(
    DriverEntry(
        'database.screen_activity.get_screen_activity_summary',
        base={'uid': UID},
        domains={'start_date': [None, T0], 'end_date': [None, T1]},
    )
)
_add(
    DriverEntry(
        'database.screen_frames.delete_conversation_screen_frame_docs', base={'uid': UID, 'conversation_id': 'conv-1'}
    )
)
_add(
    DriverEntry('database.screen_frames.get_conversation_screen_frames', base={'uid': UID, 'conversation_id': 'conv-1'})
)
_add(
    DriverEntry(
        'database.screen_frames.list_screen_frame_cleanups', base={'bucket': 'bucket-1'}, neutrals={'limit': _LIMIT}
    )
)

_add(DriverEntry('database.short_term_memories.tombstone_source', base={'uid': UID, 'source_id': 'src-1'}))
_add(
    DriverEntry(
        'database.smart_merge.find_preceding_conversations',
        base={'uid': UID, 'source': 'omi', 'created_before': T0},
        domains={
            'discarded': [False, True],
            'transaction': [None, ref_transaction()],
            'client_device_id': [None, 'pendant-1'],
        },
        neutrals={'limit': _LIMIT_OPT},
    )
)
_add(
    CoveredByEntry(
        'database.smart_merge.absorb_conversation',
        covered_by=(
            'database.smart_merge.find_preceding_conversations',
            'database.smart_merge.has_intervening_discarded',
            'utils.conversations.recording_intervals.evidence',
        ),
        reason='the discarded-barrier scan runs inside absorb_attempt through '
        'has_intervening_discarded/find_preceding_conversations, so the terminal '
        'stream records under those callees, never under absorb_conversation. '
        'The revision-debt hook is a pure payload update with no query or read; '
        'passing the stored privacy state to the transcript codec adds no query. '
        'The WAL custody guard uses the donor, survivor and ancestor rows the transaction already read. '
        'The listen epoch bump around the commit (SCA-6366) is Redis only. '
        'Pair and ancestor markers are read by document reference. '
        'Sync copies reuse the bounded recording interval queries inside the transaction.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.smart_merge.absorb_conversation'],
    )
)
_add(
    DriverEntry(
        'database.smart_merge.has_intervening_discarded',
        base={
            'uid': UID,
            'survivor': {'id': 'conv-p', 'finished_at': T0},
            'donor': {
                'id': 'conv-n',
                'source': 'omi',
                'client_device_id': 'pendant-1',
                'started_at': T0 + timedelta(minutes=5),
                'created_at': T0 + timedelta(minutes=5),
            },
        },
        domains={'transaction': [None, ref_transaction()]},
    )
)
_add(
    DriverEntry(
        'database.staged_tasks.batch_update_staged_scores', base={'uid': UID, 'scores': [{'id': 'task-1', 'score': 1}]}
    )
)
_add(
    DriverEntry(
        'database.staged_tasks.clear_page', base={'uid': UID, 'collection': 'staged_tasks', 'after': 'a', 'limit': 25}
    )
)
_add(DriverEntry('database.staged_tasks.clear_staged_tasks', base={'uid': UID}))
_add(DriverEntry('database.staged_tasks.create_staged_task', base={'uid': UID, 'description': 'shape-task'}))
_add(DriverEntry('database.staged_tasks.get_active_staged_tasks_for_compatibility', base={'uid': UID}))
_add(DriverEntry('database.staged_tasks.get_all_staged_tasks_for_migration', base={'uid': UID}))
_add(
    DriverEntry(
        'database.staged_tasks.get_staged_tasks', base={'uid': UID}, neutrals={'limit': _LIMIT, 'offset': _OFFSET}
    )
)
_add(DriverEntry('database.staged_tasks.get_top_staged_task_for_promotion', base={'uid': UID}))
_add(
    DriverEntry(
        'database.staged_tasks.promote_staged_task',
        base={'uid': UID},
        domains={
            'task_id': [None, 'task-1'],
            'include_staged_id': [False, True],
            'action_item_id': [None, 'ai-1'],
            'reservation_kind': [None, 'create', 'existing'],
        },
    )
)
_add(
    DriverEntry(
        'database.staged_tasks.restore_legacy_conversation_items',
        base={'uid': UID},
        domains={'cursor': [None, 'cursor-1']},
        neutrals={'limit': _LIMIT},
    )
)


def _seed_go_status(client, combo, trial):
    # A cancelled receipt exits after the bounded lookup and needs no privacy reads.
    client.queue_results(
        [
            client.snapshot(f'users/{UID}/sync_content_ledger/receipt', {'engine': 'go', 'status': 'owner_cancelled'}),
        ]
    )


_add(
    DriverEntry(
        'utils.sync.go_batch_status._go_status_ledger_row',
        base={'uid': UID, 'job_id': 'bp_go_shape'},
        setup=_seed_go_status,
        patchers=(
            _stub('utils.sync.stage.current_stage', 'prod'),
            lambda client: unittest.mock.patch('database._client.get_data_plane_firestore_client', return_value=client),
        ),
    )
)


_add(
    CoveredByEntry(
        'database.task_recommendations._cleanup_expired_snapshot_receipts',
        covered_by=(
            'database.task_recommendations.get_context_snapshot',
            'database.task_recommendations.list_open_loop_snapshots',
            'database.task_recommendations.replace_context_snapshot',
            'database.task_recommendations.replace_open_loop_snapshot',
        ),
        reason='receipt cleanup observed inside all four listed consumers',
    )
)
_add(
    CoveredByEntry(
        'database.task_recommendations._first_chain_record',
        covered_by=('database.task_recommendations.create_outcome',),
        reason='chain lookup observed inside the create_outcome driver only',
    )
)
_CONTEXT_SNAPSHOT = NormalizedContextSnapshot(device_id='dev-1', snapshot_id='snap-1', generated_at=T0, expires_at=T0)
_OPEN_LOOP_SNAPSHOT = OpenLoopSnapshot(
    device_id='dev-1',
    owner='owner-1',
    runtime_id='runtime-1',
    workstream_id='ws-1',
    conversation_id='conv-1',
    context_packet_version='v1',
    generated_at=T0,
    expires_at=T1,
)


def _seed_outcome_chain(client, combo, trial):
    """Trial 0 serves the chain from ``task_interventions``.

    Trial 1 empties the interventions lookup so ``create_outcome`` falls back
    to ``task_feedback`` (``database/task_recommendations.py`` ``create_outcome``),
    recording the fallback collection's distinct query shape.
    """
    if trial == 0:
        client.queue_results(
            [client.snapshot(f'users/{UID}/task_interventions/iv-1', {'subject_kind': 'task', 'subject_id': 'task-1'})]
        )
    else:
        client.queue_results([])
        client.queue_results(
            [
                client.snapshot(
                    f'users/{UID}/task_feedback/fb-1',
                    {'feedback_subject_kind': 'task', 'feedback_subject_id': 'task-1'},
                )
            ]
        )


def _seed_expired_context_snapshot(client, combo, trial):
    module = importlib.import_module('database.task_recommendations')
    payload = _CONTEXT_SNAPSHOT.model_dump(mode='python')
    payload['account_generation'] = 0
    path = f'users/{UID}/{module.CONTEXT_SNAPSHOTS_COLLECTION}/{module._stable_id("context", 0, "dev-1")}'
    client.documents[path] = payload


def _seed_canonical_product_state(client, combo, trial):
    """Queue a generation-matched workstream row so nested per-workstream queries run.

    ``account_generation`` is a domain: 0 records the unfiltered collection
    queries (the production default), 1 records the ``account_generation ==``
    filter; the seeded row always matches the driven generation so the
    ``workstreams/{id}/artifact_refs`` and ``workstreams/{id}/events``
    (``order_by sequence DESC``) queries execute in every combo. The
    consume-once queues feed the four top-level collections and both nested
    subcollections in call order.
    """
    payload: dict = {}
    if combo['account_generation']:
        payload['account_generation'] = combo['account_generation']
    client.queue_results([])
    client.queue_results([])
    client.queue_results([])
    client.queue_results([client.snapshot(f'users/{UID}/workstreams/ws-1', payload)])
    client.queue_results([])
    client.queue_results([])


_add(
    DriverEntry(
        'database.task_recommendations.create_outcome',
        base={
            'uid': UID,
            'request': OutcomeCreate(
                attribution_chain_id='chain-1',
                subject_kind=FeedbackSubjectKind.task,
                subject_id='task-1',
                outcome_code=TaskIntelligenceOutcomeCode.task_completed,
            ),
            'idempotency_key': 'key-1',
            'now': T0,
        },
        neutrals={
            'account_generation': (0, 'generation fence; fixed seeded scope, same filter set for any value'),
        },
        setup=_seed_outcome_chain,
        trials=2,
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.get_context_snapshot',
        base={'uid': UID, 'device_id': 'dev-1', 'now': T0},
        neutrals={
            'account_generation': (0, 'generation fence; fixed seeded scope, same filter set for any value'),
        },
        setup=_seed_expired_context_snapshot,
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.list_active_override_dedupe_keys',
        base={'uid': UID, 'now': T0},
        neutrals={
            'account_generation': (1, 'generation fence; fixed seeded scope, same filter set for any value'),
        },
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.list_open_loop_snapshots',
        base={'uid': UID, 'device_id': 'dev-1', 'now': T0, 'account_generation': 1},
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.load_canonical_product_state',
        base={'uid': UID},
        domains={
            'account_generation': [0, 1],
        },
        setup=_seed_canonical_product_state,
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.replace_context_snapshot',
        base={'uid': UID, 'snapshot': _CONTEXT_SNAPSHOT},
        domains={'idempotency_key': [None, 'key-1']},
        neutrals={
            'account_generation': (0, 'generation fence; fixed seeded scope, same filter set for any value'),
        },
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.replace_open_loop_snapshot',
        base={'uid': UID, 'snapshot': _OPEN_LOOP_SNAPSHOT},
        domains={'idempotency_key': [None, 'key-1']},
        neutrals={
            'account_generation': (0, 'generation fence; fixed seeded scope, same filter set for any value'),
        },
    )
)
_add(
    DriverEntry(
        'database.task_recommendations.save_projection',
        base={
            'uid': UID,
            'device_scope': 'dev-1',
            'projection': WhatMattersNowProjection(
                evaluation_id='eval-1',
                output_version='v1',
                material_version='m1',
                generated_at=T0,
                expires_at=T1,
                recommendations=[],
            ),
            'decisions': [],
        },
        neutrals={
            'account_generation': (0, 'generation fence; fixed seeded scope, same filter set for any value'),
        },
    )
)


def _seed_trends_categories(client, combo, trial):
    """Queue one valid category so the nested ``topics`` streams execute.

    The consume-once queues feed the top-level ``trends`` stream (one
    ``ceo`` category) and the per-category ``trends/{id}/topics`` stream.
    """
    client.queue_results([client.snapshot('trends/trend-ceo-1', {'id': 'trend-ceo-1', 'category': 'ceo'})])
    client.queue_results([])


_add(DriverEntry('database.trends.get_trends_data', setup=_seed_trends_categories))

_add(
    CoveredByEntry(
        'database.user_usage._aggregate_stats',
        covered_by=(
            'database.user_usage.get_current_user_usage',
            'database.user_usage.get_monthly_usage_stats',
            'database.user_usage.get_yearly_usage_stats',
        ),
        reason='aggregation consumer observed inside all three listed stat drivers',
    )
)
_add(
    CoveredByEntry(
        'database.user_usage._current_month_llm_usage_docs',
        covered_by=(
            'database.user_usage.get_monthly_bucket_call_count',
            'database.user_usage.get_monthly_chat_usage',
            'database.user_usage.get_usage_by_plan',
        ),
        reason='month-scoped doc scan observed inside all three listed consumers',
    )
)
_add(
    CoveredByEntry(
        'database.user_usage._local_period_usage',
        covered_by=('database.user_usage.get_current_user_usage',),
        reason='period usage helper reached by the current usage driver',
    )
)
_add(
    CoveredByEntry(
        'database.user_usage._read_all_time_usage',
        covered_by=('database.user_usage.get_all_time_usage_stats',),
        reason='all-time scan reached by the all-time stats driver',
    )
)


def _monthly_total_transaction_boundary(client):
    module = importlib.import_module('database.monthly_usage_totals')
    # Recorder transactions capture shapes; real commit/retry semantics are
    # proved separately against the loopback emulator.
    return unittest.mock.patch.object(module, '_rebuild', module._rebuild.to_wrap)


def _monthly_total_user(client, combo, trial):
    client.documents[f'users/{UID}'] = {'synthetic': True}


_add(
    DriverEntry(
        'database.monthly_usage_totals.read_monthly_totals',
        base={'uid': UID, 'date': T0},
        domains={'start_date': [None, T0], 'ready_only': [False, True]},
        neutrals={'shadow_metadata': (None, 'observation envelope does not affect query selection')},
        setup=_monthly_total_user,
        patchers=(
            _stub('database.monthly_usage_totals.lever_enabled', True),
            _stub('database.monthly_usage_totals.usage_month_epoch', 'v1'),
            _monthly_total_transaction_boundary,
        ),
    )
)
_add(
    DriverEntry(
        'database.monthly_usage_totals.establish_verified_month',
        base={'uid': UID, 'date': T0},
        setup=_monthly_total_user,
        patchers=(
            _stub('database.monthly_usage_totals.usage_month_epoch', 'v1'),
            _monthly_total_transaction_boundary,
        ),
    )
)
_add(
    CoveredByEntry(
        'database.monthly_usage_totals._month_rows',
        covered_by=('database.monthly_usage_totals.read_monthly_totals',),
        reason='enabled cold reader observes the unchanged year/month query',
    )
)
_add(
    CoveredByEntry(
        'database.monthly_usage_totals._rebuild',
        covered_by=('database.monthly_usage_totals.read_monthly_totals',),
        reason='transaction orchestrator; its only query is recorded under _month_rows in the cold reader driver',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.monthly_usage_totals._rebuild'],
    )
)
_add(DriverEntry('database.user_usage.get_all_time_usage_stats', base={'uid': UID}))
_add(
    DriverEntry(
        'database.user_usage.get_current_user_usage',
        base={'uid': UID},
        domains={'period': ['today', 'monthly', 'yearly'], 'tz_name': [None, 'UTC'], 'now': [None, T0]},
    )
)
_add(DriverEntry('database.user_usage.get_daily_history_for_month', base={'uid': UID, 'date': T0}))
_add(
    DriverEntry(
        'utils.backfill_hours_cap.transcribed_seconds_for_day',
        base={'uid': UID, 'day': FROZEN_TODAY},
    )
)
_add(DriverEntry('database.user_usage.get_hourly_history_for_today', base={'uid': UID, 'start': T0, 'end': T1}))
_add(
    DriverEntry(
        'database.user_usage.get_monthly_bucket_call_count',
        base={'uid': UID, 'bucket': 'desktop_chat'},
        domains={'now': [None, T0]},
    )
)
_add(DriverEntry('database.user_usage.get_monthly_chat_usage', base={'uid': UID}, domains={'now': [None, T0]}))
_add(DriverEntry('database.user_usage.get_monthly_history_for_year', base={'uid': UID, 'date': T0}))
_add(
    DriverEntry(
        'database.user_usage.get_monthly_usage_stats',
        base={'uid': UID, 'date': T0},
        neutrals={'_shadow_metadata': (None, 'observation envelope does not affect query selection')},
    )
)
_add(
    DriverEntry(
        'database.user_usage.get_monthly_usage_stats_since',
        base={'uid': UID, 'date': T0, 'start_date': T0},
        neutrals={'_shadow_metadata': (None, 'observation envelope does not affect query selection')},
    )
)


def _shadow_snapshot_stream(query, *_args, **_kwargs):
    # Both legs use the SDK's original structured query. The historical
    # consistency selector is exercised against the loopback emulator.
    return query.stream()


_add(
    DriverEntry(
        'database.user_usage.read_hourly_usage_for_shadow',
        base={'uid': UID, 'date': T0, 'timeout': 5.0, 'read_time': T0, 'stream_snapshot': _shadow_snapshot_stream},
        domains={'start_date': [None, T0]},
    )
)
_add(DriverEntry('database.user_usage.get_today_usage_stats', base={'uid': UID, 'start': T0, 'end': T1}))
_add(USAGE_UNITS_DRIVER)
_add(
    CoveredByEntry(
        'database.usage_units.read_usage_month',
        covered_by=('database.usage_units.get_usage_units',),
        reason='shared month builder called by the public reader and cold/900-second session refresh; current-bucket refresh uses document get_all only',
    )
)
_add(DriverEntry('database.user_usage.get_usage_by_plan', base={'uid': UID}, domains={'now': [None, T0]}))
_add(DriverEntry('database.user_usage.get_yearly_history', base={'uid': UID}))
_add(DriverEntry('database.user_usage.get_yearly_usage_stats', base={'uid': UID, 'date': T0}))
_add(DriverEntry('database.users.count_people', base={'uid': UID}))
_add(DriverEntry('database.users.get_all_ratings', domains={'rating_type': ['memory_summary', 'other']}))
_add(
    CoveredByEntry(
        'database.users._StatusPage.stream',
        covered_by=('database.users.get_pending_deletion_wipes',),
        reason=(
            'the reconciler\'s bounded per-status page (SCA-7909): equality on wipe_status ordered by document id, '
            'limit max(limit, 200); a later pass adds start_after on the same order, served by the same index'
        ),
    )
)
_add(
    DriverEntry(
        'database.users.get_pending_deletion_wipes',
        neutrals={
            'limit': _LIMIT,
            'stale_after': (timedelta(minutes=10), 'staleness bound; fixed'),
            'running_stale_after': (timedelta(minutes=10), 'staleness bound; fixed'),
        },
    )
)
_add(
    DriverEntry(
        'database.account_deletion_recheck.list_due_t7_rechecks',
        neutrals={
            'limit': _LIMIT,
            'firestore_client': (None, 'injected Firestore client; uses default data-plane client'),
            'now': _NOW,
        },
    )
)
_add(
    DriverEntry(
        'database.account_deletion_analytics.list_due_analytics_erases',
        neutrals={
            'limit': _LIMIT,
            'after': (None, 'cursor inside the same ordered query; does not alter its shape'),
            'firestore_client': (None, 'injected Firestore client; uses default data-plane client'),
            'now': _NOW,
        },
    )
)
_add(
    DriverEntry(
        'database.account_deletion_recheck.scan_overdue_deletions',
        neutrals={
            'firestore_client': (None, 'injected Firestore client; uses default data-plane client'),
            'now': _NOW,
        },
    )
)
_add(
    DriverEntry(
        'database.person_aliases.list_people',
        base={'uid': UID},
        domains={'limit': [None, 200]},
        neutrals={
            'include_dismissed': (False, 'post-read visibility filter; does not alter the Firestore query shape'),
            'memoize': (False, 'task-attempt memo opt-in; read-through only, does not alter the Firestore query shape'),
            'memo_site': ('other', 'closed telemetry site; does not alter the Firestore query shape'),
        },
    )
)
_add(DriverEntry('database.person_aliases.find_person_by_name', base={'uid': UID, 'name': 'shape-name'}))
_add(
    DriverEntry(
        'database.people.get_or_create_person_by_name',
        base={'uid': UID, 'data': {'id': 'person-1', 'name': 'shape-name'}},
    )
)
_add(DriverEntry('database.users.get_task_integrations', base={'uid': UID}))
_add(DriverEntry('database.users.get_user_by_stripe_customer_id', base={'customer_id': 'cus_1'}))
_add(DriverEntry('database.users.resolve_deletion_wipe_job_id', base={'wipe_job_id': 'job-1'}))

_add(
    DriverEntry(
        'database.workstreams.get_goal_detail',
        base={'uid': UID, 'goal_id': 'goal-1'},
        setup=_seed(f'users/{UID}/goals/goal-1', _GOAL_DOC),
    )
)
_add(
    DriverEntry(
        'database.workstreams.get_workstream_detail',
        base={'uid': UID, 'workstream_id': 'ws-1'},
        setup=_seed(
            f'users/{UID}/workstreams/ws-1',
            {
                'workstream_id': 'ws-1',
                'title': 'shape-ws',
                'objective': 'shape-obj',
                'status': 'open',
                'created_at': T0,
                'updated_at': T0,
            },
        ),
    )
)
_add(
    SkipEntry(
        'database.workstreams.import_task_goal_links',
        reason='AST doc-get false positive: the entire body is transactional document '
        'get/set/update writes (control, receipt, task, goal, workstream refs); '
        'no where/stream/query terminal exists',
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.import_links_documents'],
    )
)
_add(
    DriverEntry(
        'database.workstreams.list_artifact_descriptors',
        base={'uid': UID, 'workstream_id': 'ws-1'},
        neutrals={'limit': _LIMIT},
    )
)
_add(DriverEntry('database.workstreams.list_continuation_checkpoints', base={'uid': UID, 'workstream_id': 'ws-1'}))
_add(
    DriverEntry(
        'database.workstreams.list_open_workstreams',
        base={'uid': UID},
        domains={'account_generation': [None, 1]},
        neutrals={'limit': (500, 'page bound; fixed')},
    )
)
_add(
    DriverEntry(
        'database.workstreams.list_workstream_events',
        base={'uid': UID, 'workstream_id': 'ws-1'},
        domains={'after_sequence': [0, 5]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.workstreams.list_workstreams_for_goal',
        base={'uid': UID, 'goal_id': 'goal-1'},
        domains={'include_archived': [False, True]},
        neutrals={'limit': _LIMIT},
    )
)

_add(DriverEntry('database.x_posts.count_x_posts', base={'uid': UID}))
_add(DriverEntry('database.x_posts.get_newest_tweet_id', base={'uid': UID}))
_add(
    DriverEntry(
        'database.x_posts.get_pending_memory_extraction_posts',
        base={'uid': UID},
        neutrals={'limit': (200, 'page bound; fixed')},
    )
)
_add(
    DriverEntry(
        'database.x_posts.get_x_posts',
        base={'uid': UID},
        domains={'kind': [None, 'kind-1']},
        neutrals={'limit': _LIMIT},
    )
)

_add(
    CoveredByEntry(
        'database.firestore_query_types.FirestoreQuerySpec.build',
        covered_by=(
            'database.mcp_conversation_pages.get_mcp_conversation_cards',
            'database.mcp_conversation_pages.get_mcp_conversation_cards_page',
            'database.memories.count_memories_created',
            'database.memories.scan_memories_created_at_page',
            'database.memories.scan_memories_updated_at_page',
        ),
        reason='generic dataclass builder; it returns query objects and the terminals '
        'execute inside its consumers, so it never appears as a caller',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.firestore_query_types.FirestoreQuerySpec.build'],
    )
)

_add(
    DriverEntry(
        'database.sync_recording_lineage.get_recording_generations',
        base={'uid': UID, 'origin_id': 'recording-1', 'started_before': T1, 'finished_after': T0},
        domains={'include_capture_evidence': [False, True]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    DriverEntry(
        'database.sync_recording_lineage.get_origin_generation',
        base={'uid': UID, 'origin_id': 'recording-1'},
        domains={'include_capture_evidence': [False, True]},
        neutrals={'limit': _LIMIT},
    )
)
_add(
    CoveredByEntry(
        'database.sync_recording_lineage._rows',
        covered_by=(
            'database.sync_recording_lineage.get_recording_generations',
            'database.sync_recording_lineage.get_origin_generation',
        ),
        reason='list-materializing helper; its query.stream() terminal is observed for both lineage readers',
    )
)

_add(
    DriverEntry(
        'database.conversation_terminal_title.dead_letter_conversation_updates',
        base={
            'uid': UID,
            'conversation': {'source': 'omi', 'transcript_segments': []},
            'conversation_ref': ref_document(f'users/{UID}/conversations/conv-1'),
            'transaction': ref_transaction(),
            'failure_code': 'processing_failed',
            'time_zone_for_uid': None,
        },
        neutrals={'calendar_probe': (None, 'precomputed evidence; photo query runs before calendar policy')},
    )
)
_add(
    CoveredByEntry(
        'database.conversation_terminal_title._has_described_photo',
        covered_by=('database.conversation_terminal_title.dead_letter_conversation_updates',),
        reason='photo-description probe streams the photos subcollection inside the caller transaction '
        'when a retryable failure row has no transcript text',
    )
)

_add(
    DriverEntry(
        'database.conversation_terminal_title.kept_row_terminal_update',
        base={
            'uid': UID,
            'conversation': {'source': 'omi', 'transcript_segments': []},
            'conversation_ref': ref_document(f'users/{UID}/conversations/conv-1'),
            'base_update': {'status': 'completed'},
            'time_zone_for_uid': None,
        },
        domains={
            'path': ['orphan_terminal', 'byok_abandoned', 'oversized_terminal'],
            'assess_empty_transcript': [True, False],
        },
        neutrals={'transaction': (ref_transaction(), 'snapshot fence; does not change the photo query shape')},
    )
)
_add(
    DriverEntry(
        'database.conversation_terminal_title.with_terminal_relevance',
        base={
            'uid': UID,
            'conversation': {'source': 'omi'},
            'base': {'status': 'completed'},
            'texts': [],
            'decoded': True,
            'path': 'dead_letter',
            'conversation_ref': ref_document(f'users/{UID}/conversations/conv-1'),
            'transaction': ref_transaction(),
        },
        neutrals={'calendar_probe': (None, 'precomputed evidence; photo query runs before calendar policy')},
    )
)

for entry in (
    *batch_pipeline_entries(),
    *allowance_hold_entries(),
    *lifecycle_metrics_entries(),
    *batch_privacy_entries(),
    *home_feed_entries(),
    *conversations_v3_entries(),
    CoveredByEntry(
        'database.conversations_v3_live._recent_window_query',
        covered_by=(
            'database.conversations_v3_live.recent_windows',
            'database.conversations_v3_live.request_recording_finish',
            'database.conversations_v3_live.request_named_finish',
        ),
        reason='Builds the indexed filters; live lookup and Finish execute the query with their own field masks.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations_v3_live._recent_window_query'],
    ),
    CoveredByEntry(
        'database.conversations_v3._oldest_pending',
        covered_by=('database.conversations_v3.load', 'database.conversations_v3.clear_terminal_pending'),
        reason='Builds the indexed oldest pending page; both callers execute it.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations_v3._oldest_pending'],
    ),
    CoveredByEntry(
        'database.conversations_v3._pending_started_between',
        covered_by=('database.conversations_v3._head_check',),
        reason='Builds the indexed page of pending recordings that started in a time window; _head_check executes it.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations_v3._pending_started_between'],
    ),
    CoveredByEntry(
        'database.conversations_v3.record_blocked',
        covered_by=('database.conversations_v3._head_check',),
        reason='The park itself is a fenced point transaction on the builder lease plus field-masked point reads '
        'of the listed ids. Re-reviewed for #29267 and SCA-9374. A due head checks isolation with one '
        'bounded pending query before the transaction. Size holds require isolation. Deleted targets can '
        'take completed peers. A cached point membership check for a due budget head varies only '
        'the upper timestamp of that same query. '
        'Both source and derived groups fence revisions with one masked BatchGet of up to 32 sources '
        'in the lease transaction. Direct size parks read one attention '
        'document by deterministic id per newly held source '
        'before writing it. Re-reviewed for #31026. The existing builder lease transaction reads the '
        'prior observation from the lease and writes v3_backoff_owner_observed_at in the same update. '
        'No additional query or index.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations_v3.record_blocked'],
    ),
    CoveredByEntry(
        'database.conversations_v3.commit_projection',
        covered_by=(
            'database.conversations_v3.merge_donors_have_tasks',
            'database.memories.linked_conversation_ids',
            'database.transcript_multipart.parts_for_removal',
            'utils.conversations.recording_intervals.evidence',
        ),
        reason='Multipart removals enumerate bounded child IDs in the parent transaction. '
        'Refinement and live repair use the same bounded donor-task query and write point markers with donor redirects. '
        'Backfill uses that task query and scans projected memory links before writing a removal marker and deleting. '
        'Original playback handles and changes to their claimant use the existing transactional snapshots and planned rows. '
        'The Home index bit is derived from the flags already present in those writes. '
        'Native settlement only updates existing documents and their recording claims. '
        'The Go chase guard checks the lease and source snapshots already read by this transaction. '
        'Write elision uses only the projection snapshots already read under revision fences. '
        'The collision record and commit meter add no query: on a lock failure the record re-reads by reference '
        'the documents the commit had already loaded. Re-reviewed 2026-11-26: discarded sources clear '
        'their pending marker using the same fenced point update as deleted sources. '
        'Linked backfill replacements use the existing task and memory query results and loaded claims. '
        'Unlocked paging carries unvisited IDs and the cursor into the existing builder lease write; no new query. '
        'Re-reviewed 2026-11-26 (SCA-2918 locked-closure allowance): each batch after the first renews the pass '
        'lease (builder or backfill-builder) with a transactional point read and update of that one lease document, '
        'behind CONVERSATIONS_V3_COMMIT_LEASE_RENEWAL; the locked-closure batch cap only counts the planned batches '
        'before any read and raises LockedBatchCap; the daily attempt counter moved to load (a point transaction on the '
        'builder lease document); no new query. Re-reviewed 2026-11-27: for a closure past the origin bound the '
        'batch cap is decided before any lake upload (no Firestore read); no new query. Re-reviewed 2026-11-27 (Codex r4715443730): a locked-closure batch preloads its transcript '
        'pointers from the lake before its transaction and runs its body at most three times; no new Firestore query. '
        'The locked-closure cap is now decided on one preparation pass with uploads deferred '
        '(transcript_pointer.deferred_offloads); no new Firestore query. Re-reviewed 2026-11-29 (#26705): the row '
        'codec moved to encode_row, unchanged and shared with the v3 size check; a checked row commits its checked '
        'encoding, every staged row and source claim update is size-guarded before it is sent, and a checked row\'s '
        'speaker-storage telemetry is reported after its write. Re-reviewed 2026-12-01: when published part IDs '
        'leave the checked manifest, read exactly one reserved marker by document ID in the same transaction. '
        'The due sweep is registered separately. No new Firestore query inside projection. '
        'Re-reviewed 2026-11-30 (#26771): the stored settlement deadline uses the source snapshot '
        'already read by the commit fence, only for owners config.settle_older_enabled admits; a past-deadline '
        'settlement wake is rotated in preview_wakes before it meets the source\'s other wakes. No new query. '
        'Re-reviewed 2027-01-02: the existing transactional point reads check every planned row before '
        'unchanged writes are skipped. No new query. Re-reviewed 2026-12-02 (End request series): a staged row that '
        'gets its first valid title also gets the instant (v3_first_title_at), decided from the projection '
        'snapshot already read under the revision fence, in a row the batch writes anyway; no new query. '
        'SCA-6675 compares the planned landing and content revision with the same loaded source snapshot '
        'before the first automatic lock. A mismatch takes the existing source_changed retry. No new query. '
        'Re-reviewed 2026-12-03: card receipts use the existing batch plan, retry counter and committed write set. '
        'SCA-6675 short neighbours come from the loaded derived rows. The final transaction checks their existing '
        'revision, custody and tombstone by ID, then patches visibility by ID. Overflow reuses source pending wakes. '
        'Re-reviewed 2026-12-05 (SCA-6950): after a committed failure transition the automatic summary retry arm '
        'blind-merges one queue document by ID (users/{uid}/summary_auto_retry/{id}); no read and no new query. '
        'Re-reviewed 2026-12-09 (#27655): a source claim update is size-guarded against the source snapshot the '
        'commit fence already read, and the tombstone lookup keeps the ids it found for the park log; the same '
        'transactional point reads and point updates, no new query. The new-id existence read also keeps what it '
        'found for the target_exists park log; on that refusal it reads every new id instead of stopping at the first. '
        'A target_deleted refusal also names, from the plan and the tombstone reads it already made, the recordings '
        'that feed the deleted ids (Conflict.feeders, Conflict.head). No new read. '
        'Re-reviewed 2026-12-11 (#27655/#28074): SIZE_HELD recordings patch claims only and keep pending/purge fields; no new query. '
        'Re-reviewed 2026-12-12: failed first splits reuse inline sizes for quarantine without additional reads. '
        'SCA-2520 prepares claim growth from the fenced source snapshot and writes immutable parts by digest. '
        'Readback compares the staged patch against the same by-ID reread. No new query. '
        'Re-reviewed 2026-12-16: source receipt recordings whose untrusted claims all target quarantined rows '
        'mirror pre_pairing_quarantined, home_hidden_reason, and pre_pairing_quarantine_expires_at from the already-loaded plan; no new query. '
        'Re-reviewed 2026-12-25: a failed write is sorted by the shared size-limit text check; no new query. '
        'Re-reviewed 2026-12-26: a commit reads the tombstones of the recordings that join a conversation, by ID in one '
        'more BatchGet of its transaction; at most one per loaded recording, none if nothing joins, no new query. '
        'Task removal and unchanged privacy field checks reuse the revision fence snapshots. '
        'Sync inputs recheck the same bounded interval queries before writes. Each batch advances only its own staged claims.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.conversations_v3.commit_projection'],
    ),
    *memory_ledger_drivers(),
    *outside_drivers.DRIVERS.values(),
    *outside_drivers.COVERED_BY.values(),
    *outside_drivers.SKIPS.values(),
    *dream_drivers.DRIVERS.values(),
    *dream_drivers.COVERED_BY.values(),
    *dream_drivers.SKIPS.values(),
):
    _add(entry)


# Account-purge verification: bounded single-field read of one route's operation journal.
_add(
    DriverEntry(
        'database.pinecone_partition_state._uncertain_operation_refs',
        base={'ref': ref_document('pinecone_partition_routes/route-1'), 'transaction': ref_transaction()},
        neutrals={'limit': (2, 'uncertain_count + 1 overflow bound; not filter-affecting')},
    )
)
for _name in ('_outstanding_mutations_allow_account_purge', 'outstanding_mutations_allow_account_purge'):
    _add(
        CoveredByEntry(
            f'database.pinecone_partition_state.{_name}',
            covered_by=('database.pinecone_partition_state._uncertain_operation_refs',),
            reason='transactional wrapper; its only query is _uncertain_operation_refs',
            expect_observed=False,
            body_digest=BODY_DIGEST[f'database.pinecone_partition_state.{_name}'],
        )
    )

_add(
    DriverEntry(
        'database.action_item_refresh.task_refs',
        base={'user': ref_document(f'users/{UID}'), 'conversation_id': 'conv-1', 'transaction': ref_transaction()},
    )
)


def _refresh_seed(client, combo, trial):
    client.documents[f'users/{UID}/conversations/conv-1'] = {'id': 'conv-1'}
    client.documents[f'users/{UID}/conversations/donor-1'] = {'deleted': True, 'smart_merge': {'survivor_id': 'conv-1'}}


_add(
    DriverEntry(
        'database.action_item_refresh.replace',
        base={'uid': UID, 'conversation_id': 'conv-1', 'items': [{'description': 'Buy paint', 'completed': False}]},
        setup=_refresh_seed,
        patchers=(_redis_noop('database.action_items.bump_action_items_list_version'),),
    )
)
_add(
    CoveredByEntry(
        'database.action_item_refresh.stage_rewrite',
        covered_by=('database.action_item_refresh.replace',),
        reason='transaction body shared with the first capture; needs an open store transaction',
    )
)
_add(
    DriverEntry(
        'database.action_item_refresh.reconcile',
        base={'uid': UID, 'conversation_id': 'conv-1', 'items': [], 'expected_revision': None},
        domains={'donor_id': [None, 'donor-1'], 'merged': [False, True]},
        setup=_refresh_seed,
        patchers=(_redis_noop('database.action_item_refresh.bump_action_items_list_version'),),
    )
)

_add(
    DriverEntry(
        'database.action_item_refresh.keeps_tasks',
        base={'uid': UID, 'conversation_id': 'conv-1', 'earlier_notes_made_any': False, 'effects_only': False},
    )
)
_add(
    DriverEntry(
        'database.action_item_refresh.undo_merge',
        base={'uid': UID, 'conversation_id': 'conv-1', 'from_deleted': lambda row: False},
        patchers=(_redis_noop('database.action_item_refresh.bump_action_items_list_version'),),
    )
)
_add(
    DriverEntry(
        'database.action_item_refresh.carry_touched',
        base={'uid': UID, 'source_id': 'donor-1', 'target_id': 'conv-1'},
        domains={'removing': [False, True]},
        setup=_refresh_seed,
        patchers=(_redis_noop('database.action_item_refresh.bump_action_items_list_version'),),
    )
)
_add(
    DriverEntry(
        'database.action_item_refresh.are_new',
        base={'uid': UID, 'conversation_id': 'conv-1', 'items': []},
    )
)
_add(
    DriverEntry(
        'database.action_item_refresh.has_unmatched',
        base={'uid': UID, 'conversation_id': 'conv-1', 'items': []},
    )
)
_add(
    CoveredByEntry(
        'database.action_item_refresh._membership',
        (
            'database.action_item_refresh.keeps_tasks',
            'database.action_item_refresh.has_unmatched',
            'database.action_item_refresh.are_new',
        ),
        'One transactional snapshot of the conversation and its task rows; all callers run it.',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.action_item_refresh._membership'],
    )
)

# Proactivity v2: real serving builders, empty owner-safe page and mature cohort.
_add(
    DriverEntry(
        'database.proactivity.list_feed',
        base={'uid': UID},
        neutrals={
            'limit': _LIMIT,
            'cursor': ('', 'first page; keyset does not alter index shape'),
            'now': (T0, 'fixed UTC observation time'),
        },
        setup=_seed(f'users/{UID}', {'subscription': {'plan': 'basic'}}),
    )
)


def _synthetic_proactivity_registry(_client):
    # The production producer registry is empty after the mentor/follow-up
    # deletion; ledger drivers still validate against synthetic rows.
    from unittest.mock import patch

    from config.proactivity_v2 import Producer
    from tests.support.synthetic_proactivity_producers import COMMITMENT_FOLLOWUP, MENTOR_V2

    rows = {row['name']: Producer.model_validate(row) for row in (MENTOR_V2, COMMITMENT_FOLLOWUP)}
    return patch('config.proactivity_v2.producers', lambda: rows)


_add(
    DriverEntry(
        'database.proactivity.refresh_health',
        base={'name': 'commitment_followup'},
        neutrals={'now': (T0, 'fixed UTC cohort boundary')},
        patchers=(_synthetic_proactivity_registry,),
    )
)
_add(
    CoveredByEntry(
        'database.proactivity.feed_query',
        covered_by=('database.proactivity.list_feed',),
        reason='Query builder consumed by the serving parent',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.proactivity.feed_query'],
    )
)
_add(
    CoveredByEntry(
        'database.proactivity.cohort_query',
        covered_by=('database.proactivity.refresh_health',),
        reason='Query builder consumed by the serving parent',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.proactivity.cohort_query'],
    )
)


_add(
    DriverEntry(
        'database.proactivity.purge_source_items',
        base={'uid': UID, 'source_kind': 'action_item', 'source_id': 'item-1'},
    )
)


# Producer serving paths use bounded history and canonical source mappings.
def _proactivity_producer_clock(_client):
    # utc_now is imported from config, outside the harness's module clock scope.
    return unittest.mock.patch('database.proactivity_producers.utc_now', return_value=T0)


_add(DriverEntry('database.proactivity_producers.delivered_mentor_items', base={'uid': UID}))
_add(
    DriverEntry(
        'database.proactivity_producers.record_mentor_reply',
        base={'uid': UID},
        patchers=(_proactivity_producer_clock,),
    )
)
_add(
    DriverEntry(
        'database.proactivity_producers.record_task_completion',
        base={'uid': UID, 'task_id': 'item-1'},
        patchers=(_proactivity_producer_clock,),
    )
)

_add(
    CoveredByEntry(
        'database.proactivity_producers.mentor_history_query',
        covered_by=('database.proactivity_producers.delivered_mentor_items',),
        reason='Builder consumed by its registered serving parent',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.proactivity_producers.mentor_history_query'],
    )
)

_add(
    CoveredByEntry(
        'database.proactivity_producers.recent_mentor_query',
        covered_by=('database.proactivity_producers.record_mentor_reply',),
        reason='Builder consumed by its registered serving parent',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.proactivity_producers.recent_mentor_query'],
    )
)

_add(
    CoveredByEntry(
        'database.proactivity_producers.task_items_query',
        covered_by=('database.proactivity_producers.record_task_completion',),
        reason='Builder consumed by its registered serving parent',
        expect_observed=False,
        body_digest=BODY_DIGEST['database.proactivity_producers.task_items_query'],
    )
)

_add(
    SkipEntry(
        'database.merged_sources._claim_one',
        reason='Source decisions read documents by id. The listing and open merge queries have their own drivers.',
        body_digest=BODY_DIGEST['database.merged_sources._claim_one'],
    )
)

_add(
    SkipEntry(
        'database.merged_sources.recheck',
        reason='Source decisions read documents by id. The listing and open merge queries have their own drivers.',
        body_digest=BODY_DIGEST['database.merged_sources.recheck'],
    )
)

_add(
    SkipEntry(
        'database.merged_sources.claim',
        reason='Source decisions read documents by id. The listing and open merge queries have their own drivers.',
        body_digest=BODY_DIGEST['database.merged_sources.claim'],
    )
)

_add(
    SkipEntry(
        'llm_gateway.gateway.idempotency._request_body',
        reason='FastAPI Request.stream() reads incoming HTTP body bytes, without a Firestore query.',
        body_digest=BODY_DIGEST['llm_gateway.gateway.idempotency._request_body'],
    )
)

_add(
    SkipEntry(
        'services.users.data_export_iterators.iter_user_child_collections',
        reason='Export walk: streams whole subcollections of one owner, named at run time by '
        'DocumentReference.collections(); no filter or order, so no composite index.',
        body_digest='c133a6dde502864dbd469a117e3052f1e28230005133d49072040ae3af50f2d7',
    )
)

_add(
    SkipEntry(
        'database.client_telemetry.recent_owner_ids',
        reason='Ops helper streams the rate-limit collection by document id only '
        '(no query filters); the ingest path is the registered driver via '
        'database.client_telemetry.accept_batch.',
        body_digest='65fe8200d7ad9418b793ccb0fa53a172b2576a80bba644caa3b36cdb53b74510',
    )
)

_add(
    SkipEntry(
        'database.omi_flags.read_all',
        reason='Omi flag store lives in its own Firestore project (OMI_FLAGS_FIRESTORE_PROJECT), not the '
        'customer database this index contract covers; streams the ~30-doc omi_flags collection with no '
        'filters, once per process per version change.',
        body_digest='58b65fc434cd3253a55aa54c6defc2a4cfc40dc33b565326b6c688eb8ed374d3',
    )
)

_add(
    SkipEntry(
        'database.omi_flags.read_audit',
        reason='Operator CLI history read in the separate flag project: one equality filter on key over the '
        'small omi_flags_audit collection (single-field index, sorted in Python); never a serving path.',
        body_digest='12ee243338e5fc080b8e2f81223586837bb454f8d8e14d711f3805c74e258cfa',
    )
)

_add(
    SkipEntry(
        'services.first_week_summary_closeout.durable_outcome_counts',
        reason='One operator readback after the first-week cohort closes; streams at most nine fixed '
        'aggregate documents and is not a serving query path. Its reads are included in the SCA-4790 '
        'maintenance collection budget.',
        body_digest=BODY_DIGEST['services.first_week_summary_closeout.durable_outcome_counts'],
    )
)

_add(
    DriverEntry(
        'database.client_telemetry_ops.channel_roster',
        domains={'owners': [set(), {UID}]},
    )
)
_add(
    DriverEntry(
        'database.client_telemetry_ops.purge_expired_observations',
        neutrals={'now': _NOW, 'batch_limit': _PAGE},
    )
)

_add(
    SkipEntry(
        'database.open_loops.get_loops',
        reason='Open-loop daily pass streams the whole per-user open_loops '
        'subcollection by document id only (no filters, no order — expiry, '
        'retention and the open cap keep it small by contract); decode and '
        'status filtering happen in Python, not as Firestore filters.',
        body_digest=BODY_DIGEST['database.open_loops.get_loops'],
    )
)


# Messaging FIFO admission owns a declared status/created_at index; remaining queries are scans.
def _messaging_cleanup(client):
    return unittest.mock.patch.object(client, 'recursive_delete', lambda ref: None, create=True)


def _messaging_identity(client, combo, trial):
    client.documents['channel_identities/link'] = {'uid': UID, 'active': True}


def _messaging_session(client, combo, trial):
    client.documents['users/' + UID + '/chat_sessions/session'] = {'channel_events_migrated': True}
    client.documents['users/' + UID] = {'name': 'synthetic'}


def _messaging_legacy_session(client, combo, trial):
    _messaging_session(client, combo, trial)
    client.documents['users/' + UID + '/chat_sessions/session'] = {'id': 'session'}


def _messaging_claim(client, combo, trial):
    client.documents['channel_identities/link/inbox/job'] = {'status': 'pending', 'created_at': T0, 'payload': '{}'}


def _messaging_supersede(client, combo, trial):
    client.documents['channel_identities/link/inbox/job'] = {'status': 'running', 'created_at': T0, 'chat': 'c'}


def _messaging_decryption(client):
    return unittest.mock.patch('utils.encryption.decrypt', lambda value, uid: '{}')


def _messaging_visibility(client):
    return unittest.mock.patch.dict('os.environ', {'OMI_MESSAGING_CHANNELS': 'on', 'OMI_MESSAGING_CHANNELS_UIDS': UID})


from database.messaging import MessagingStore

_messaging_store = MessagingStore()
for method, base, setup in (
    ('links', {'uid': UID}, None),
    ('events', {'uid': UID, 'session_id': 'session'}, _messaging_legacy_session),
    ('migrate_event_fences', {'uid': UID, 'session_id': 'session'}, _messaging_legacy_session),
    (
        'append_event',
        {'uid': UID, 'session_id': 'session', 'event': {'id': 'new', 'at': '', 'content': 'synthetic'}},
        _messaging_session,
    ),
    ('pending', {'message': SimpleNamespace(channel='loopback', provider='fake', external_user_id='external')}, None),
    ('superseding_pending', {'path': 'channel_identities/link/inbox/job'}, _messaging_supersede),
    ('unlink', {'uid': UID, 'link_id': 'link'}, _messaging_identity),
    ('delete_account', {'uid': UID}, None),
):
    _add(
        DriverEntry(
            'database.messaging.MessagingStore.' + method,
            base={'self': _messaging_store, **base},
            setup=setup,
            domains={'limit': [1, 40]} if method == 'events' else {},
            patchers=(_messaging_cleanup, _messaging_decryption),
        )
    )
_add(
    DriverEntry(
        'database.messaging.MessagingStore._claim',
        base={'self': _messaging_store, 'path': 'channel_identities/link/inbox/job'},
        neutrals={'now': _NOW},
        domains={'take_head': [False, True]},
        setup=_messaging_claim,
        patchers=(_messaging_cleanup, _messaging_decryption),
    )
)
_add(
    DriverEntry(
        'database.channel_visibility.visible_sessions',
        base={'uid': UID},
        patchers=(
            _messaging_visibility,
            # Drivers run outside serving bootstrap/function fixtures. Model a
            # successful empty cohort document with the explicit synthetic env fallback.
            lambda client: unittest.mock.patch('config.rollout_cohorts._membership_resolver', legacy_membership),
        ),
    )
)

_add(
    DriverEntry(
        'database.messaging.MessagingStore.pending_jobs',
        base={'self': _messaging_store, 'channel': 'loopback', 'provider': 'fake'},
        domains={'limit': [1, 100]},
    )
)

_add(
    DriverEntry(
        'database.messaging.MessagingStore.claim_expired',
        base={'self': _messaging_store, 'channel': 'telegram', 'provider': 'telegram'},
        domains={'limit': [1, 20]},
    )
)
_add(
    DriverEntry(
        'database.messaging.MessagingStore.prepare_launch',
        base={'self': _messaging_store},
        neutrals={'now': _NOW},
        patchers=(lambda client: unittest.mock.patch('config.messaging.channel_enabled', lambda channel: False),),
    )
)


def _messaging_retention_candidate(client, combo, trial):
    path = 'channel_identities/unknown'
    row = {'active': False, 'last_inbound_at': T0 - timedelta(days=40)}
    client.documents[path] = row
    client.queue_results([])  # expired proofs
    client.queue_results([client.snapshot(path, row)])
    client.queue_results(
        [client.snapshot(path + '/inbox/ambiguous', {'status': 'running'})] if combo['limit'] == 1 else []
    )


_add(
    DriverEntry(
        'database.messaging.MessagingStore.cleanup',
        base={'self': _messaging_store},
        neutrals={'now': _NOW},
        domains={'limit': [1, 100], 'retention_days': [7, 30]},
        setup=_messaging_retention_candidate,
        patchers=(_messaging_cleanup,),
    )
)


from utils.messaging.undo import UndoStore

_add(
    DriverEntry(
        'utils.messaging.undo.UndoStore.prune_expired',
        base={'self': UndoStore(_messaging_store), 'uid': UID, 'session': 'session'},
        domains={'now': [None, T0]},
    )
)


_add(
    DriverEntry(
        'database.chat_receipts.message_receipt_snapshot',
        base={'user_ref': ref_document(f'users/{UID}'), 'message_id': 'msg-1', 'transaction': ref_transaction()},
    )
)


_add(
    DriverEntry(
        'utils.sync.cap_hold.pending_holds',
        base={'uid': UID},
        neutrals={'limit': (10, 'bounded recovery page; does not affect filters')},
    )
)
_add(
    DriverEntry(
        'utils.sync.held_audio_summary._load_rows',
        base={'uid': UID},
    )
)


def _summary_migration_pages(client, combo, trial):
    client.queue_results(
        [
            client.snapshot(
                f'users/{UID}/stt_cap_holds/held-{i:04d}', {'state': 'held', 'seconds': 1, 'listed_at': i + 1}
            )
            for i in range(400)
        ]
    )
    client.queue_results([])


def _summary_migration_writes(client):
    # This driver resumes from transaction-written summary markers. The shape
    # recorder normally discards writes; persist only this driver's set markers.
    from tests.support.firestore_shape_recorder import RecordingTransaction

    original = RecordingTransaction._commit  # pyright: ignore[reportPrivateUsage] -- wrap the recorder's commit hook

    def commit(tx, *args, **kwargs):
        for operation, reference, data in tx._write_ops:
            if operation == 'set':
                client.documents[reference.path] = dict(data)
        return original(tx, *args, **kwargs)

    return unittest.mock.patch.object(RecordingTransaction, '_commit', commit)


_add(
    DriverEntry(
        'utils.sync.cap_hold._ensure_held_audio_summary',
        base={'uid': UID},
        setup=_summary_migration_pages,
        patchers=(_summary_migration_writes,),
    )
)
_add(DriverEntry('database.locked_content.has_recoverable_locked_content', base={'uid': UID}))
_add(
    CoveredByEntry(
        'database.locked_content.unlock_query_rows',
        covered_by=(
            'database.action_items.unlock_all_action_items',
            'database.conversations.unlock_all_conversations',
            'database.memories.unlock_all_memories',
        ),
        reason='Shared batch mechanics and bounded projection exercised by upgrade/reset unlock drivers',
    )
)


from database.chat_context import ChatContextStore

_context_store = ChatContextStore(messaging=_messaging_store)


def _context_boundary(client, combo, trial):
    client.documents['users/' + UID] = {'name': 'synthetic'}
    client.documents['users/' + UID + '/chat_sessions/session'] = {'id': 'session'}
    client.documents['users/' + UID + '/messages/boundary'] = {
        'id': 'boundary',
        'chat_session_id': 'session',
        'created_at': T0,
    }
    client.queue_results(
        [
            client.snapshot(
                'users/' + UID + '/messages/boundary',
                client.documents['users/' + UID + '/messages/boundary'],
            )
        ]
    )


_add(
    DriverEntry(
        'database.chat_context.ChatContextStore.source_page',
        base={'self': _context_store, 'uid': UID, 'session_id': 'session', 'before_id': 'boundary'},
        domains={'limit': [1, 40], 'cursor': [None, {'id': 'previous', 'at': T0.isoformat()}]},
        neutrals={'timeout': (None, 'RPC deadline only; the foreground access check reads by document path')},
        setup=_context_boundary,
    )
)

_add(
    DriverEntry(
        'database.chat_context_reads.get_recent_activity',
        base={'uid': UID},
        domains={'since': ['', T0.isoformat()], 'exclude_session': [None, 'session']},
    )
)


_add(
    DriverEntry(
        'utils.enrichment.outbox.sweep',
        domains={'cursor': [True, False]},  # legacy checkpointed pass vs contract (b) pass from the oldest due row
        neutrals={
            'now': (T0.timestamp(), 'operand clock only'),
            'limit': _LIMIT,
            'discard': (None, 'privacy callback runs per row after the query'),
            'client': (None, 'defaults to the shared Firestore client'),
            'wake': (None, 'task creator runs per row after the query'),
            'settle_parked': (None, 'settlement callback runs per row after the query'),
        },
        patchers=(
            _stub('utils.enrichment.outbox._mutate', None),
            _stub('utils.enrichment.outbox.owns_runtime', True),
            # The independently driven metrics reader has a process-local
            # throttle, so it must not change this driver's repeated captures.
            _stub('utils.enrichment.scan.observe', None),
        ),
    )
)


_add(
    DriverEntry(
        'utils.enrichment.tail_repair.due_markers',
        neutrals={'now': (T0.timestamp(), 'retry clock operand only'), 'limit': _LIMIT},
        domains={'after': [None, (T0.timestamp(), 'tail-synthetic')]},
    )
)


_add(
    DriverEntry(
        'utils.enrichment.outbox.due_rows',
        neutrals={
            'now': (T0.timestamp(), 'operand clock only'),
            'limit': _LIMIT,
            'client': (None, 'defaults to the shared Firestore client'),
        },
    )
)


from database.outbox_provider_stt import FirestoreProviderSttOutbox

_provider_stt_outbox = FirestoreProviderSttOutbox(
    privacy_blocked=lambda owner_id, payload: False,
    create_wake=lambda row_id, token, available_at: None,
    collection='batch_pipeline_prod_provider_stt_outbox',
)
for _method in ('claim', 'sweep', 'sweep_running', 'sweep_held'):
    _add(
        DriverEntry(
            f'database.outbox_provider_stt.FirestoreProviderSttOutbox.{_method}',
            base={'self': _provider_stt_outbox},
            neutrals={
                'now': (T0.timestamp(), 'operand clock only; due/lease checks run per row after the query'),
                **(
                    {'n': (4, 'claim count; bounds the page only'), 'lease_seconds': (1800, 'lease length only')}
                    if _method == 'claim'
                    else {'limit': _LIMIT}
                ),
            },
        )
    )


_add(
    DriverEntry(
        # SCA-4790 close-out: one sparse collection-group page of uncounted
        # first-week conversations whose stored window has ended, oldest first.
        'database.first_week_queries.due_first_week_conversations',
        neutrals={
            'now': (T0.timestamp(), 'timestamp operand only'),
            'limit': (100, 'per-query ceiling; the tick time budget bounds the pass'),
        },
    )
)

_add(
    DriverEntry(
        'database.summary_debt_queries.due_conversations',
        neutrals={
            'now': (T0.timestamp(), 'timestamp operand only'),
            'limit': (500, 'per-query ceiling; shared tick budget is enforced by caller'),
        },
        domains={
            'phase': ['near_expiry', 'newest'],
            'after': [
                None,
                {'due': T0.timestamp(), 'path': 'users/synthetic/conversations/c'},
                {
                    'phase': 'newest',
                    'window': 0,
                    'pending': None,
                    'due': T0.timestamp(),
                    'path': 'users/synthetic/conversations/c',
                },
                {'due': T0.timestamp(), 'pending': T0.timestamp() - 60, 'path': 'users/synthetic/conversations/c'},
                *[
                    {
                        'phase': 'newest',
                        'window': 72 * 3600,
                        'due': due,
                        'pending': T0.timestamp() - 60,
                        'path': 'users/synthetic/conversations/c',
                    }
                    for due in (0, -10, T0, float('inf'))
                ],
                {
                    'due': T0.timestamp() - 300000,
                    'pending': T0.timestamp() - 300000,
                    'path': 'users/synthetic/conversations/c',
                },
                *[
                    {
                        'phase': phase,
                        'window': window,
                        'due': T0.timestamp() - 1,
                        'pending': T0.timestamp() - (window - 100 if phase == 'near_expiry' else 60),
                        'path': 'users/synthetic/conversations/c',
                    }
                    for phase in ('near_expiry', 'newest')
                    for window in (72 * 3600, 0)
                ],
            ],
        },
        trials=2,
        patchers=(
            lambda _: unittest.mock.patch(
                'database.summary_debt_queries.max_age_seconds', side_effect=cycle((72 * 3600, 0))
            ),
        ),
    )
)

_add(
    DriverEntry(
        'utils.processing_backlog_worker._page',
        base={'uid': UID},
        # The malformed cursor domain proves the defensive rewind builds the
        # same cursorless shape as None instead of a server-rejected query.
        domains={
            'kind': ['audio', 'text'],
            'cursor': [None, {'at': 1, 'id': 'cursor'}, {'at': None, 'id': ''}],
        },
    )
)
_add(
    DriverEntry(
        'database.funded_usage_session.LegacyUsageSession.read',
        base={'self': LegacyUsageSession(), 'uid': UID, 'launch': T0},
    )
)
_add(
    CoveredByEntry(
        'database.funded_usage_session.read_month',
        covered_by=('database.funded_usage_session.LegacyUsageSession.read',),
        reason='Cold session executes this monthly builder; warm checks read explicit hour documents.',
    )
)
# Background-only discovery. Each boolean field has its own automatic single-field
# index; point reads of all memberships on serving requests need no query index.
_add(
    DriverEntry(
        'database.rollout_cohorts.read_cohort_members',
        domains={
            'name': [
                'prod:batch-pipeline-recovery',
                'prod:dream-agent',
                'prod:no-server-text',
                'dev:batch-pipeline-recovery',
                'dev:dream-agent',
                'dev:no-server-text',
            ]
        },
        neutrals={'timeout': (10.0, 'per-RPC budget; does not change the query shape')},
    )
)


# W3 stuck-state census (SCA-2119): the exporter samples every registered stock.
# Every entry is a domain member, so one driver iteration per stock proves its
# count and oldest-age query shape is served by the generated manifest.
from config.batch_census import ENTRIES as _CENSUS_ENTRIES, WAITING_CLOCKS as _WAITING_CLOCKS

_add(
    DriverEntry(
        'database.batch_census_export.sample_waiting_ages',
        domains={'entry': [entry for entry in _CENSUS_ENTRIES if entry.key in _WAITING_CLOCKS]},
        neutrals={
            'now': (1_700_000_000.0, 'fixed observation used only to resolve age thresholds'),
            'timeout': (60.0, 'per-RPC budget'),
        },
    )
)
_add(
    DriverEntry(
        'database.batch_census_export.sample_entry',
        domains={'entry': list(_CENSUS_ENTRIES)},
        neutrals={
            'now': (1_700_000_000.0, 'sample moment; resolves relative age cutoffs only'),
            'timeout': (60.0, 'per-RPC budget; does not change the query shape'),
        },
    )
)
_add(
    DriverEntry(
        'database.batch_census_export.sample_oldest',
        domains={'entry': list(_CENSUS_ENTRIES)},
        neutrals={
            'now': (1_700_000_000.0, 'sample moment; resolves relative age cutoffs only'),
            'timeout': (60.0, 'per-RPC budget; does not change the query shape'),
        },
    )
)
_add(
    CoveredByEntry(
        'database.batch_census_export._oldest_clock',
        covered_by=('database.batch_census_export.sample_entry', 'database.batch_census_export.sample_oldest'),
        reason='The one clock-only oldest-row projection shared by the full sample and the hourly '
        'stocks\' oldest-only sample; each driver observes its shape inside this helper.',
    )
)
_add(
    CoveredByEntry(
        'database.batch_census_export._partitioned_count',
        covered_by=('database.batch_census_export.sample_entry',),
        reason='The exporter driver exercises the stock-specific snapshot count ranges and optional '
        'execution explain through this helper; '
        'each aggregation shape is observed inside the helper.',
    )
)
_add(
    CoveredByEntry(
        'database.batch_census_export._scope',
        covered_by=('database.batch_census_export.sample_entry',),
        reason='Collection scope builder consumed by the registered exporter driver; the recorded shape '
        'is attributed to sample_entry, so the pin is reviewed rather than observed',
        expect_observed=False,
        body_digest='239ed05dc6fef88f4ed8a88b870867f37623329cb96d8b1131278a52a3652dc8',
    )
)
_add(
    CoveredByEntry(
        'database.batch_census_export._filtered',
        covered_by=('database.batch_census_export.sample_entry',),
        reason='Filter builder consumed by the registered exporter driver; the recorded shape is '
        'attributed to sample_entry, so the pin is reviewed rather than observed',
        expect_observed=False,
        body_digest='6bac588e6afae4b032a876bd6944c4e0a6ec9e5f6ef9a37a0a744ddc940cf4e7',
    )
)


# People with held recordings (SCA-6004): one ordered seek per owner and held state.
from database.stuck_people import HELD_CAUSES as _HELD_CAUSES

_add(
    DriverEntry(
        'database.stuck_people.next_held_job',
        domains={'state': list(_HELD_CAUSES)},
        neutrals={
            'after': ('5', 'owner-key lower bound; always present'),
            'before': ('6', 'owner-key upper bound; always present'),
            'seen': (None, 'cursor within the same filters and order'),
        },
    )
)
_add(
    DriverEntry(
        'database.stuck_people.oldest_owner_job',
        domains={'state': ['record_pending', 'record_recovery_waiting']},
        neutrals={'owner_id': ('u1', 'one owner; always present')},
    )
)
_add(
    SkipEntry(
        'database.stuck_people.held_people',
        reason='Loops over next_held_job and oldest_owner_job, both registered; it adds no query shape.',
        body_digest=BODY_DIGEST['database.stuck_people.held_people'],
    )
)

_add(
    DriverEntry(
        'database.cap_hold_redrive.page',
        neutrals={'limit': _LIMIT},
        domains={
            'kind': ['choices', 'staging', 'cleanup', 'handoff'],
            'after': [None, 'users/synthetic/processing_backlog/current'],
        },
    )
)
_add(
    DriverEntry(
        'database.cap_hold_redrive.discover',
        neutrals={'limit': _LIMIT},
        domains={'kind': ['choices', 'staging', 'cleanup', 'handoff']},
    )
)
_add(
    DriverEntry(
        'database.summary_auto_retry.due_page',
        base={'now': T0},
        neutrals={'limit': _LIMIT},
        # SCA-7909 resume cursor: the implicit (due_at, __name__) order, so no new index.
        domains={'after': [None, (T0, 'users/synthetic/summary_auto_retry/c1')]},
    )
)
_add(
    DriverEntry(
        'database.cap_hold_redrive.fleet_snapshot',
        neutrals={'timeout': (60.0, 'per-RPC budget; does not change the query shape')},
    )
)


# WQ7 canonical_statuses_dedupe: the lever-on helper batches missing-ID lookups as
# __name__ IN document-reference queries (<=30 per batch) over the two owner
# collections: memory_items first, then memory_historical_overrides for IDs still
# missing. Queue order per trial matches that read order for the combo's ID list
# (the queue is FIFO across both collections, so every queued row must be consumed).
from utils.memory.memory_service import MemoryService as _WQ7MemoryService

_WQ7_IDS = [f'mem-{i}' for i in range(31)]


def _seed_canonical_status_pairs(client, combo, trial):
    items = f'users/{UID}/memory_items'
    overrides = f'users/{UID}/memory_historical_overrides'
    ids = combo.get('memory_ids') or []
    # Every trial below consumes its whole queue for either combo size.
    if trial == 0:
        return  # both queries stream empty
    if len(ids) < 31:
        # small combos: trial 1 items answers everything; trial 2 overrides answer everything.
        if trial == 1:
            client.queue_results([client.snapshot(f'{items}/{i}', {'id': i, 'status': 'active'}) for i in ids])
        else:
            client.queue_results([])
            client.queue_results(
                [client.snapshot(f'{overrides}/{i}', {'id': i, 'suppression': 'tombstoned'}) for i in ids]
            )
        return
    if trial == 1:
        # 31 IDs, batch 1 (ids[0:30]) fully answered by items; batch 2 misses, overrides answer.
        client.queue_results([client.snapshot(f'{items}/{i}', {'id': i, 'status': 'active'}) for i in ids[:30]])
        client.queue_results([])
        client.queue_results([client.snapshot(f'{overrides}/{ids[30]}', {'id': ids[30], 'suppression': 'hidden'})])
        return
    if trial == 2:
        # 31 IDs: batch 1 items answers 15, overrides 0; batch 2 items empty, overrides answer the last ID.
        client.queue_results([client.snapshot(f'{items}/{i}', {'id': i, 'status': 'active'}) for i in ids[:15]])
        client.queue_results([])
        client.queue_results([])
        client.queue_results([client.snapshot(f'{overrides}/{ids[30]}', {'id': ids[30], 'suppression': 'tombstoned'})])
        return
    # trial 3 + 31 IDs: batch 1 items answers 15, overrides 0; batch 2 items empty, overrides answer the last ID.
    client.queue_results([client.snapshot(f'{items}/{i}', {'id': i, 'status': 'active'}) for i in ids[:15]])
    client.queue_results([])
    client.queue_results([])
    client.queue_results([client.snapshot(f'{overrides}/{ids[30]}', {'id': ids[30], 'suppression': 'hidden'})])


_add(
    DriverEntry(
        'utils.memory.compatibility_reads.developer_status_snapshots',
        base={'uid': UID, 'memory_ids': _WQ7_IDS},
        neutrals={'budget': _BUDGET},
    )
)


_add(
    DriverEntry(
        'utils.memory.memory_service.MemoryService._canonical_statuses_by_query',
        base={'self': _WQ7MemoryService(), 'uid': UID},
        domains={'memory_ids': [['mem-1'], _WQ7_IDS], 'search_receipts': [False, True]},
        neutrals={'budget': _BUDGET},
        setup=_seed_canonical_status_pairs,
        trials=4,
        patchers=(_stub('config.firestore_read_levers.lever_enabled', True),),
    )
)


for _key, _reason in (
    (
        'database.jobstore.backfill._pages',
        'Lane 12 A6 staging backfill (operator Cloud Run job, never serving): pages one batch collection '
        'ordered by document id only (built-in single-field order, no filter, no composite index).',
    ),
    (
        'database.jobstore.backfill.backfill_table',
        'Lane 12 A6 staging backfill: consumes _pages; no query of its own.',
    ),
    (
        'database.jobstore.backfill.backfill',
        'Lane 12 A6 staging backfill: loops backfill_table per table; no query of its own.',
    ),
    (
        'database.jobstore.reconcile._primary_keys',
        'Bounded reconcile-page operator CLI only, never serving: one batch collection page ordered by '
        'document id, optional document-id start_after, and explicit limit; bounded RPC with retries disabled. '
        'No filters or composite index; built-in document-id ordering only.',
    ),
    (
        'database.jobstore.reconcile.process_page',
        'Bounded reconcile-page operator CLI only: orchestrates the pinned _primary_keys helper for primary '
        'discovery or a limited PG key page, then exact-key primary get_all rereads. No additional Firestore '
        'query shape; row/read/statement/deadline budgets and commit-only cursor checked by '
        'tests/unit/test_jobstore_reconcile.py.',
    ),
):
    _add(SkipEntry(_key, reason=_reason, body_digest=BODY_DIGEST[_key]))


# Support operator CLI (scripts/support/ops.py): audited, ticket-scoped operator reads; list_legal_holds also batch cleanup.
for _key, _reason in (
    (
        'database.legal_holds.list_legal_holds',
        'Support operator CLI `hold list`, and batch artifact cleanup at most once a minute (SCA-8001): bounded '
        'limit() scan of the small legal_holds collection by document id (no filter, no order); active/review '
        'state filtered in Python.',
    ),
    (
        'database.deletion_requests.marked_uids',
        'Mass and marketing sends (utils/mass_sends.py), once per run: plain scan of the small deletion_requests '
        'collection, whose documents Support sets by hand (no filter, no order); the cleared ones are dropped in '
        'Python.',
    ),
    (
        'utils.support.holds._events',
        'Support operator CLI `hold status` only: bounded limit() read of one account\'s '
        'legal_holds/{uid}/events subcollection in default document-id order (no filter, no order_by, '
        'no composite index); the newest are kept in Python.',
    ),
    (
        'utils.support.holds._held_deferred_deletes',
        'Support operator CLI `hold status/release` only: one account\'s deleted_conversations tombstones, '
        'paged by document id (built-in __name__ order, start_after, limit) up to a fixed cap; held_deferred '
        'filtered in Python.',
    ),
    *(
        (
            f'utils.support.early_recordings.{name}',
            'Support operator CLI and API `early-recordings` only: one account\'s conversations with a single '
            'equality filter on a boolean mark (automatic single-field index, no order_by, no composite index), '
            'field-masked.',
        )
        for name in ('_marked', '_opened', '_rows')
    ),
    (
        'utils.support.waiting_recordings._marked',
        'Support operator CLI and API `early-recordings status` only: one account\'s conversations, four reads with a '
        'single equality filter each on a mark (automatic single-field index, no order_by, no composite index), '
        'field-masked.',
    ),
    (
        'utils.support.held_uploads._held_ledger_rows',
        'Internal support API `held-uploads` only (audited, ticket-scoped, approver-gated): one account\'s '
        'sync_content_ledger rows with a single equality filter on status (automatic single-field index, no '
        'order_by, no composite index), field-masked, explicit limit; legacy protocol filtered in Python.',
    ),
    (
        'utils.support.uploads._receipts',
        'Support operator uploads status only. One account, field mask, no filter and a limit. '
        'Automatic single-field index, no composite.',
    ),
    (
        'utils.support.retention._select_conversations',
        'Support operator CLI `retention check` only: one account\'s conversations, created_at range with '
        'order on the same field and an explicit cap (single-field index, no composite).',
    ),
):
    _add(SkipEntry(_key, reason=_reason, body_digest=BODY_DIGEST[_key]))


# Transparent raw-snapshot transport: the callers above continue to own every
# filter/index shape. Direct drivers also cover this wrapper's empty-query path.
for _function in ('_source_read', '_source_iter_read'):
    _add(
        DriverEntry(
            f'database.released_memory_projection.{_function}',
            base={'query': ref_query(f'users/{UID}/memory_items')},
            neutrals={
                'budget': _BUDGET,
                **({'offset_reads': (None, 'raw-query offset accounting')} if _function == '_source_iter_read' else {}),
            },
        )
    )
_add(
    DriverEntry(
        'database.released_memory_projection.projected_stream_iter',
        base={'query': ref_query(f'users/{UID}/memory_items')},
        domains={'surface': ['canonical_scan', 'historical_scan', 'list_window', 'status_pairs', 'mcp_cards']},
        neutrals={'budget': _BUDGET, 'offset_reads': (None, 'raw-query offset accounting')},
    )
)


from database.batch_final_pass_retry import FinalPassRetries

_add(
    DriverEntry(
        'database.batch_final_pass_retry.FinalPassRetries.due',
        base={'self': FinalPassRetries()},
        neutrals={'now': (T0.timestamp(), 'due-time range operand only'), 'limit': _LIMIT},
        # SCA-7909 resume cursor: the implicit (repair_after, __name__) order, so no new index.
        domains={'after': [None, (T0.timestamp(), 'synthetic-obligation')]},
        patchers=(_stub('utils.sync.stage.current_stage', 'prod'),),
    )
)

# A2 portable list view uses the existing export reader; serving budgeted reads
# stay at their original module owners. Purges are synthetic conformance only.
_add(
    DriverEntry(
        'database.action_items.FirestoreActionItems.purge',
        base={'self': _PortRepoArgument(FirestoreActionItems), 'space_id': UID},
        profiles=(CallerProfile('conformance-purge', {}, serving=False),),
    )
)
_add(
    DriverEntry(
        'database.goals.FirestoreGoals.purge',
        base={'self': _PortRepoArgument(FirestoreGoals), 'space_id': UID},
        profiles=(CallerProfile('conformance-purge', {}, serving=False),),
    )
)
_add(
    DriverEntry(
        'database.workstreams.FirestoreWorkstreams.purge',
        base={'self': _PortRepoArgument(FirestoreWorkstreams), 'space_id': UID},
        profiles=(CallerProfile('conformance-purge', {}, serving=False),),
    )
)

_add(
    CoveredByEntry(
        'database.action_items.FirestoreActionItems.iter_all',
        covered_by=('database.action_items.iter_all_action_items',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.action_items.FirestoreActionItems.iter_all'],
    )
)

_add(
    CoveredByEntry(
        'database.action_items.FirestoreActionItems.list_ids',
        covered_by=('database.action_items.get_action_item_ids',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.action_items.FirestoreActionItems.list_ids'],
    )
)

_add(
    CoveredByEntry(
        'database.goals.FirestoreGoals.get_user_goal',
        covered_by=('database.goals.get_user_goal',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.goals.FirestoreGoals.get_user_goal'],
    )
)

_add(
    CoveredByEntry(
        'database.goals.FirestoreGoals.get_user_goals',
        covered_by=('database.goals.get_user_goals',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.goals.FirestoreGoals.get_user_goals'],
    )
)

_add(
    CoveredByEntry(
        'database.goals.FirestoreGoals.get_all',
        covered_by=('database.goals.get_all_goals',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.goals.FirestoreGoals.get_all'],
    )
)

_add(
    CoveredByEntry(
        'database.goals.FirestoreGoals.get_history',
        covered_by=('database.goals.get_goal_history',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.goals.FirestoreGoals.get_history'],
    )
)

_add(
    CoveredByEntry(
        'database.goals.FirestoreGoals.list_progress_events',
        covered_by=('database.goals.list_goal_progress_events',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.goals.FirestoreGoals.list_progress_events'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.list_open',
        covered_by=('database.workstreams.list_open_workstreams',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.list_open'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.list_for_goal',
        covered_by=('database.workstreams.list_workstreams_for_goal',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.list_for_goal'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.list_events',
        covered_by=('database.workstreams.list_workstream_events',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.list_events'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.list_artifact_descriptors',
        covered_by=('database.workstreams.list_artifact_descriptors',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.list_artifact_descriptors'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.list_continuation_checkpoints',
        covered_by=('database.workstreams.list_continuation_checkpoints',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.list_continuation_checkpoints'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.get_goal_detail',
        covered_by=('database.workstreams.get_goal_detail',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.get_goal_detail'],
    )
)

_add(
    CoveredByEntry(
        'database.workstreams.FirestoreWorkstreams.get_workstream_detail',
        covered_by=('database.workstreams.get_workstream_detail',),
        reason="Typed projection delegates the unchanged module query; wrapper owns no terminal.",
        expect_observed=False,
        body_digest=BODY_DIGEST['database.workstreams.FirestoreWorkstreams.get_workstream_detail'],
    )
)

_add(
    CoveredByEntry(
        'database.action_items.FirestoreActionItems._stream',
        covered_by=(
            'database.action_items.FirestoreActionItems.delete_conversation_documents',
            'database.action_items.FirestoreActionItems.retire_conversation_documents',
        ),
        reason='Terminal for moved conversation task writers.',
    )
)

_add(
    DriverEntry(
        'database.action_items.FirestoreActionItems.sync_page',
        base={'self': _PortRepoArgument(FirestoreActionItems)},
        domains={'updated_since': [None, T0]},
        neutrals={'limit': _LIMIT, 'cursor': (None, 'opaque keyset; first-page query shape')},
    )
)

_add(
    DriverEntry(
        'database.recording_facts.delete_for_conversation',
        base={'uid': UID, 'conversation_id': 'capture'},
        neutrals={'enforce_legal_hold': (True, 'controls legal-hold gate only; query shape is unchanged')},
    )
)

_add(
    DriverEntry(
        'database.pipeline_ledger.iter_window',
        base={'start': 0, 'end': 10**12, 'uid': 'u-driver'},
        domains={'limit': [1, 5000]},
    )
)
_add(
    DriverEntry(
        'database.pipeline_ledger.iter_global_window',
        base={'start': 0, 'end': 10**12},
        domains={'limit': [1, 5000]},
    )
)
_add(
    DriverEntry(
        'database.pipeline_ledger.retention_start',
        base={},
    )
)
_add(
    DriverEntry(
        'database.pipeline_ledger.census_window',
        base={'start': 0, 'end': 10**12, 'uid': 'u-driver'},
        domains={'limit': [1, 5000]},
    )
)
_add(
    DriverEntry(
        'database.pipeline_ledger_census._capture_creates',
        base={'start_epoch': 0, 'end_epoch': 10**9},
    )
)
_add(
    DriverEntry(
        'database.pipeline_ledger_census.census',
        base={'start': 0, 'end': 10**12},
        domains={'limit': [1, 5000], 'now': [None, 10**12]},
    )
)

_add(
    DriverEntry(
        'services.selfheal_pilot.get_candidates',
        setup=_seed_selfheal_pilot_candidates,
        profiles=(CallerProfile('scheduled-pilot-job', {}, serving=False),),
    )
)

for _composer_default_context_entry in composer_default_context_entries():
    _add(_composer_default_context_entry)


for _entry in (
    DriverEntry(
        'database.raw_live_routes.committed_receipts',
        base={'uid': UID, 'cid': 'conv-1'},
        neutrals={
            'limit': (64, 'inventory cap with one overflow sentinel'),
            'timeout': (10, 'RPC deadline only, orthogonal to the query shape'),
        },
    ),
    DriverEntry(
        'database.raw_live_routes.committed_and_pending_routes',
        base={'uid': UID, 'cid': 'conv-1'},
        neutrals={
            'limit': (10001, 'merge inventory cap with one overflow sentinel'),
            'timeout': (10, 'RPC deadline only, orthogonal to the query shape'),
        },
    ),
    DriverEntry(
        'utils.batch_pipeline.archive_followup.due',
        base={'work': ref_collection('sync_archive_links'), 'now': T0.timestamp()},
    ),
    DriverEntry(
        'utils.batch_pipeline.archive_followup.waiting_report',
        base={'work': ref_collection('sync_archive_links'), 'now': T0.timestamp()},
    ),
    DriverEntry(
        'utils.batch_pipeline.archive_followup.report',
        base={'work': ref_collection('sync_archive_links'), 'now': T0.timestamp()},
    ),
    DriverEntry(
        'database.archive_links.open_paths',
        base={'uid': UID},
        domains={'tx': [None, ref_transaction()], 'empty_only': [False, True]},
        patchers=(lambda client: unittest.mock.patch.dict(os.environ, {'OMI_ENV_STAGE': 'prod'}),),
    ),
    DriverEntry(
        'database.archive_links.resolve',
        base={'uid': UID, 'cid': 'conv-1'},
        domains={'tx': [None, ref_transaction()], 'manual': [True, False]},
        neutrals={
            'charge': _BUDGET,
            'edges': (None, 'remembered destinations affect resolution only after the same lookup'),
        },
    ),
    DriverEntry(
        'database.archive_links.manual_target',
        base={'uid': UID, 'cid': 'conv-1', 'tx': ref_transaction()},
        neutrals={'sure': (True, 'what an unclear answer means, after the same lookup')},
    ),
    DriverEntry(
        'database.merge_bridge_retry.has_route',
        base={'owner': ref_document(f'users/{UID}'), 'tx': ref_transaction(), 'cid': 'conv-1'},
    ),
    *(
        DriverEntry(
            f'database.merge_bridge_retry.{name}',
            base={
                'owner': ref_document(f'users/{UID}'),
                'tx': ref_transaction(),
                'client': CLIENT,
                'missing': {'donor': ('conv-1', False)},
                'sources': {'conv-1': {'private_cloud_sync_enabled': False}},
                'verified': True,
            },
            setup=_seed(f'users/{UID}', {'private_cloud_sync_enabled': False}),
            patchers=(lambda client: unittest.mock.patch.dict(os.environ, {'OMI_ENV_STAGE': 'prod'}),),
        )
        for name in ('plan', '_plan')
    ),
    DriverEntry(
        'database.conversation_merge_jobs.merged_away',
        base={'uid': UID, 'conversation_id': 'conv-1'},  # No source row: only then does it query the jobs.
    ),
    DriverEntry(
        'database.merged_sources.erased_with',
        base={'uid': UID, 'conversation_id': 'conv-1'},
    ),
    DriverEntry(
        'database.merged_sources._open_merge',
        base={'uid': UID, 'tx': ref_transaction()},
        domains={'source': ['conv-1', ['conv-1', 'conv-2']], 'cleanup': [None, 'job-1']},
    ),
    DriverEntry(
        'database.merged_sources.recording_in_merge',
        base={'uid': UID, 'recording': 'conv-1'},
        domains={'tx': [None, ref_transaction()]},
    ),
    DriverEntry(
        'database.merged_sources.listed_by_a_living',
        base={'uid': UID, 'besides': 'conv-2'},
        neutrals={
            'charge': _BUDGET,
            'cleanup': (None, 'Point reads validate the lease. _open_merge drives both limits.'),
            'former': ((), 'Filters returned rows only.'),
            'released_by': (None, 'Restricts returned listing evidence only.'),
            'first_pages': (None, 'Overlaps identical first-page reads within the transaction.'),
        },
        domains={
            'tx': [None, ref_transaction()],
            'source': ['conv-1', ['conv-1', 'conv-3']],
            'lists': [merged_sources.LISTS, merged_sources.NAMES],
            'into': [None, 'conv-3'],
        },
    ),
    DriverEntry(
        'database.raw_live_route_writes.delete_conversation_routes',
        base={'uid': UID, 'cid': 'conv-1'},
    ),
    DriverEntry(
        'utils.second_audio_comparison._routes',
        base={
            'job': SimpleNamespace(account=UID, recording='conv-1', rpc=dict),
            'bucket': 'regional',
            'prefix': f'raw-live/{UID}/conv-1/',
        },
    ),
):
    _add(_entry)


class _RefreshRun:
    """Construct the maintenance job only once the query recorder is installed."""

    def __deepcopy__(self, memo):
        job = importlib.import_module('jobs.memory_search_refresh')
        run = job.Run(job.get_data_plane_firestore_client())
        run.state = {}
        run.charge = lambda *args, **kwargs: None  # No lease or control writes in shape discovery.
        return run


def _refresh_rows(client, combo, trial):
    client.documents[f'users/{UID}'] = {'data_protection_level': 'enhanced'}
    client.documents[f'users/{UID}/memory_state/apply_control'] = dict(
        uid=UID, head_commit_id='head', account_generation=1, source_generation=1
    )
    if combo.get('sample'):
        row = dict(
            uid=UID,
            event_id='evt',
            event_type='projection_sync',
            status='pending',
            commit_id='c',
            parent_commit_id='p',
            commit_sequence=1,
            operation_id='o',
            memory_id='m',
            account_generation=1,
            source_generation=1,
            available_at=T0,
            payload=dict(action='upsert', memory_id='m', item_revision=1, content_hash='h'),
        )
        client.queue_results([client.snapshot(f'users/{UID}/memory_outbox/evt', row)])


def _refresh_read_time(client):
    return unittest.mock.patch.object(type(client.snapshot('users/test')), 'read_time', T0, create=True)


_add(
    DriverEntry(
        'jobs.memory_search_refresh.Run.work',
        base={'self': _RefreshRun(), 'enabled': True},
        domains={'sample': [0, 100]},
        setup=_refresh_rows,
    )
)
_add(
    DriverEntry(
        'jobs.memory_search_refresh.Run.project',
        base={'self': _RefreshRun(), 'user': ref_document(f'users/{UID}')},
        setup=_refresh_rows,
        patchers=(_refresh_read_time,),
    )
)
for helper in ('page', 'count'):
    _add(
        CoveredByEntry(
            f'jobs.memory_search_refresh.Run.{helper}',
            ('jobs.memory_search_refresh.Run.work',),
            'Queue discovery and the sampled owner count run in work.',
        )
    )

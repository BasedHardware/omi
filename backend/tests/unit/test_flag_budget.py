"""Flag budget: the transcription pipeline's env surface may not grow unowned (ADR 0009, which supersedes 0006).

The pipeline-architecture review (2026-10-25, section 07) found 308 pipeline env
names and 52 default-off gates, accumulated without owners or expiry. This test
inventories every literal env name read (``os.getenv`` / ``os.environ``; module
constants resolved, via ``config.policy.guard.env_reads``) under ``SCOPE`` and
compares it to ``config/flag_budget.json``.

Each allowlist entry is one of:

- ``{"seeded": "2026-10-25"}``: present when the budget was set;
- ``{"replaces": "OLD_NAME"}``: takes the slot of a name removed from the
  surface in the same change (the budget holds);
- ``{"owner": ..., "review_by": "YYYY-MM-DD"}``: an explicit exception above the
  budget, due for review on that date: renew it with a reason or delete the flag.

The manifest check ``check_flag_budget_deadlines.py`` applies UTC expiry only to
new or edited rows. The structural inventory stays clock-free so unrelated changes
remain green. The daily Feature Flag Deadlines workflow
(``scripts/check_feature_flag_registry.py``) puts lapsed and soon-due rows on the
deadline tracking issue for their owners.

A name that leaves the surface moves to the append-only ``retired`` ledger (including ``retired_history``) as
``{"on": "YYYY-MM-DD", "replaced_by": "NEW" | null}``. A replacement is valid
only when the retired entry names it, so a slot given up in an earlier change
(``replaced_by: null``) cannot be reclaimed later. ``budget`` must equal the
number of seeded + replacement entries, so a removal without a replacement
lowers the budget in the same change, and it can never exceed ``SEED_BUDGET``. Names read only through helpers (``serving_for``, kill-switch
registry lookups) or computed at runtime are not counted; the batch-stage env
ratchet covers dynamic reads under ``utils/batch_pipeline``.

Print today's inventory::

    cd backend && python tests/unit/test_flag_budget.py
"""

from __future__ import annotations

import datetime
import functools
import json
import sys
from pathlib import Path

import pytest
import yaml

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config.policy.guard import env_reads

BACKEND_DIR = Path(__file__).resolve().parents[2]
BUDGET_PATH = BACKEND_DIR / 'config' / 'flag_budget.json'
FEATURE_FLAGS_PATH = BACKEND_DIR.parent / 'config' / 'feature-flags.yaml'
SEED_BUDGET = 165  # 2026-10-25 seed; lower it when the surface shrinks, never raise it.
HELPER_KILL_SWITCHES = {
    'SYNC_LEGACY_CONFLICT_WAIT_ENABLED',
    'CLOUD_ADMISSION_GATE_ENABLED',
    'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED',
    'BATCH_RESULT_PROTOCOL_GUARD_ENABLED',
    'MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS',
    'BATCH_ORIGINAL_IDENTITY_EVIDENCE_ENABLED',
    'BATCH_PIPELINE_PROTECTED_SHARE_ENABLED',
    'HOME_SETTLED_EMPTY_WIRE_ENABLED',
    'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED',
    'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT',
    'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_UID_SHA256S',
    'PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED',
    'PUSHER_RECORD_SEAL_WAKE_ENABLED',
    'RECORD_FRESH_MERGE_ENABLED',
    'RECORD_INTAKE_EXTENDED_FRESH_ENABLED',
    'RECORD_NOTES_EAGER_ENABLED',
    'RECORD_FOLLOWUP_WAKE_ENABLED',
    'RECORD_SEAL_WAKE_PRESERVED_ENABLED',
    'BATCH_PIPELINE_FRESH_GUARD_ENABLED',
    'ENRICHMENT_AGE_GATE_UNPARK_ENABLED',
    'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED',
    'BATCH_PIPELINE_DELIVERED_SHARE_ENABLED',
    'BATCH_PROJECTION_OUTBOX',
    'PROJECTION_DRAIN_LIVE_TARGET_BACKOFF',
    'PROJECTION_DRAIN_CLAIM_AWARE',
    'PROJECTION_DRAIN_PRIVACY_BACKOFF',
    'PROJECTION_PRIVACY_REFUSAL_RESUME',
    'BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED',
    'BATCH_PIPELINE_RETAINED_DIGEST_HOLD_ENABLED',
    'BATCH_PIPELINE_RETAINED_OPUS_DIGEST_TOLERANCE_ENABLED',
    'BATCH_SOURCE_RACER_UNSETTLED_LEDGER_ENABLED',
    'BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED',
    'CONVERSATION_OCCASION_RELEVANCE_ENABLED',
    'LATE_AUDIO_SYNC_INTAKE_ENABLED',
    'CONVERSATION_MERGE_BEFORE_PROCESSING',
    'HOME_HIDE_BELOW_FLOOR_ROWS',
    'SUMMARY_PROJECTION_DEBT_ENABLED',
    'EPISODE_COMPOSER_REUSE',
    'HOME_EMPTY_OUTPUT_NOISE',
}

SCOPE = (
    'utils/batch_pipeline/**/*.py',
    'diarizer/batch_pipeline*.py',
    'config/batch_pipeline*.py',
    'config/batch_language_recovery.py',
    'config/listen_reconnect.py',
    'utils/sync/**/*.py',
    'utils/stt/**/*.py',
    'parakeet/language_gate.py',
    'config/policy/**/*.py',
    'config/prerecorded_*.py',
    'config/live_stt_*.py',
    'config/transcription_final_pass.py',
    'utils/pusher_audio_projection.py',
)


@functools.lru_cache(maxsize=None)
def _scan_pattern(backend: Path, pattern: str) -> tuple[tuple[str, str], ...]:
    """(name, file) pairs for one scope pattern; cached so the per-pattern tests pay the parse once."""
    pairs = set()
    for path in backend.glob(pattern):
        source = path.read_text(encoding='utf-8')
        # Every env read names getenv or environ somewhere (aliases included); skip the parse otherwise.
        if 'getenv' not in source and 'environ' not in source:
            continue
        relative = path.relative_to(backend).as_posix()
        pairs.update((name, relative) for name in env_reads(source) if isinstance(name, str))
    return tuple(sorted(pairs))


def scan(backend: Path = BACKEND_DIR, patterns: tuple[str, ...] = SCOPE) -> dict[str, list[str]]:
    """Map each literal env name read in scope to the files that read it."""
    found: dict[str, set[str]] = {}
    for pattern in patterns:
        for name, relative in _scan_pattern(backend, pattern):
            found.setdefault(name, set()).add(relative)
    return {name: sorted(paths) for name, paths in sorted(found.items())}


def unlisted(read: dict[str, list[str]], names: dict[str, dict]) -> list[str]:
    return [
        f'{name} (read in {", ".join(read[name])}) is not in config/flag_budget.json: remove another name and '
        f'add {{"replaces": "<OLD>"}}, or add {{"owner": ..., "review_by": "YYYY-MM-DD"}}'
        for name in sorted(set(read) - set(names))
    ]


def problems(read: dict[str, list[str]], data: dict, today: datetime.date | None = None) -> list[str]:
    """Budget violations. A passed ``review_by`` is one only when ``today`` is given (see the module docstring)."""
    names: dict[str, dict] = data['names']
    retired: dict[str, dict] = data.get('retired', {})
    out = unlisted(read, names)
    for name in sorted(name for name in set(names) - set(read) if not names[name].get('registry')):
        out.append(
            f'{name} is no longer read in scope: move it to "retired" as {{"on": "YYYY-MM-DD", "replaced_by": null}} '
            f'and lower "budget", or name its replacement, in the same change'
        )
    for old, entry in sorted(retired.items()):
        if old in names or old in read:
            out.append(f'{old} is retired but still on the surface')
        new = entry.get('replaced_by')
        if new is not None and names.get(new, {}).get('replaces') != old and new not in retired:
            out.append(f'retired {old} names replacement {new}, which has no {{"replaces": "{old}"}} entry')
    slots = 0
    for name, entry in sorted(names.items()):
        if 'seeded' in entry:
            slots += 1
        elif 'replaces' in entry:
            slots += 1
            old = entry['replaces']
            if old in names or old in read:
                out.append(f'{name} replaces {old}, which is still on the surface')
            elif retired.get(old, {}).get('replaced_by') != name:
                out.append(
                    f'{name} replaces {old}, but "retired" does not record {old} as replaced_by {name}; '
                    f'a slot can only transfer in the change that removes the old name'
                )
        else:
            owner = str(entry.get('owner', '')).strip()
            try:
                review_by = datetime.date.fromisoformat(entry.get('review_by', ''))
            except (TypeError, ValueError):
                review_by = None
            if not owner or review_by is None:
                out.append(f'{name} is above the budget and needs an "owner" and a "review_by" date')
            elif today is not None and review_by < today:
                out.append(f'{name} passed review_by {review_by} ({owner}): renew it with a reason or delete the flag')
    budget = data['budget']
    if budget > SEED_BUDGET:
        out.append(f'budget {budget} exceeds the seeded budget {SEED_BUDGET}; new names need an owner and review_by')
    if slots != budget:
        out.append(f'budget is {budget} but {slots} seeded/replacement entries remain; set "budget" to {slots}')
    return out


def _load() -> dict:
    data = json.loads(BUDGET_PATH.read_text(encoding='utf-8'))
    history = json.loads((BACKEND_DIR / data['retired_history']).read_text(encoding='utf-8'))
    assert not set(history) & set(data['retired']), 'duplicate retired flag records'
    data['retired'].update(history)
    return data


@pytest.mark.parametrize('pattern', SCOPE)
def test_scoped_env_reads_are_in_the_budget(pattern):
    found = unlisted(scan(patterns=(pattern,)), _load()['names'])
    assert not found, 'Flag budget (backend/docs/adr/0009-flag-budget-review-dates-reported.md):\n' + '\n'.join(found)


def test_pipeline_env_surface_holds_its_budget():
    # Runs after the per-pattern tests, so scan() reuses their cached parses. No clock: a ``review_by`` that
    # lapsed overnight is reported by the daily deadline workflow, not by every branch's unit suite.
    found = problems(scan(), _load())
    assert not found, 'Flag budget (backend/docs/adr/0009-flag-budget-review-dates-reported.md):\n' + '\n'.join(found)


def test_budget_file_declares_scope_and_retired_ledger():
    data = _load()
    assert tuple(data['scope']) == SCOPE
    assert isinstance(data['retired'], dict)


def test_helper_kill_switch_budget_entries_match_the_live_registry():
    data = _load()
    names = data['names']
    helper_names = {name for name, entry in names.items() if entry.get('registry')}
    # This rollout is explicitly registered although config/server_batch.py is
    # outside the pipeline scanner's scope. Keep helper kill switches separate.
    rollout_name = 'SERVER_BATCH_ONLY_WEB_PERCENT'
    assert helper_names == HELPER_KILL_SWITCHES | {
        'STT_FREE_ALLOWANCE_WATCH_ENABLED',
        'PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED',
        'CONVERSATION_TERMINAL_FAMILY_MODE',
        'BATCH_ALLOWANCE_INTAKE_PARK_ENABLED',
        'BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED',
        'BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED',
        'BATCH_IDLE_BACKLOG_OPEN_EXEMPT',
        'BATCH_IDLE_BACKLOG_LLM_MODE',
        'BATCH_HELD_DEAD_LETTER_ENABLED',
        'BATCH_PARKED_JOB_SWEEPER_ENABLED',
        'BATCH_SCAN_PARKING',
        'SERVER_BATCH_UNSUPPORTED_LANGUAGES',
        rollout_name,
        'BATCH_PIPELINE_SERVING_PROJECTION_SWEEP',
        'BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_ENABLED',
        'BATCH_PIPELINE_PROJECTION_GONE_TARGET_HEAD_ENABLED',
        'BATCH_PIPELINE_PROJECTION_HOLD_LOG_ENABLED',
        'BATCH_TIMELINESS_ALL_TIME_COUNTS_ENABLED',
        'BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED',
        'BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED',
        'BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED',
        'BATCH_PIPELINE_MERGE_QUEUED_GPU_FRESH_BYPASS_ENABLED',
        'BATCH_PIPELINE_MERGE_STALE_HEAD_PROMOTE_ENABLED',
        'BATCH_PIPELINE_MERGE_AGED_GPU_RELEASE_ENABLED',
        'BATCH_PIPELINE_READY_DISCOVERY_CURSOR_ENABLED',
        'BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED',
        'BATCH_SOURCE_REUSE_ENABLED',
    }

    # Keep this inventory check inside the fast-unit CPU budget; the C safe
    # loader has the same safe semantics and parses the full registry faster.
    registry = yaml.load(
        FEATURE_FLAGS_PATH.read_text(encoding='utf-8'), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    )
    flags = {flag['key']: flag for flag in registry['flags']}
    first_week = flags['FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED']
    assert first_week['kind'] == 'env'
    assert first_week['lifecycle'] == 'ops_kill'
    assert first_week['fail'] == 'open'
    assert first_week['summary'].startswith('Code default on')
    # Registry lanes are assigned independently of the budget exception owners.
    # The ad1268 sweep replaces account ownership; don't freeze the former account
    # or require a test edit whenever a lane takes ownership of a registry row.
    for name in helper_names:
        assert isinstance(flags[name]['owner'], str) and flags[name]['owner'].strip()
        assert flags[name]['owner'].strip().casefold() != 'dazheng'
    sweep_name = 'BATCH_PIPELINE_SERVING_PROJECTION_SWEEP'
    assert names[sweep_name]['owner'] == 'omi-pipeline / lead2'
    assert names[sweep_name]['review_by'] == '2026-12-05'
    assert flags[sweep_name]['owner'] == 'lead2'
    assert flags[sweep_name]['kind'] == 'env'
    assert flags[sweep_name]['lifecycle'] == 'ops_kill'
    assert flags[sweep_name]['fail'] == 'open'
    unsupported = names['SERVER_BATCH_UNSUPPORTED_LANGUAGES']
    assert unsupported['owner'] == 'planscost'
    assert unsupported['review_by'] == '2026-12-06'
    assert flags['SERVER_BATCH_UNSUPPORTED_LANGUAGES']['lifecycle'] == 'config_switch'
    assert flags['SERVER_BATCH_UNSUPPORTED_LANGUAGES']['decision'] == 'keep'
    assert 'review_by' not in flags['SERVER_BATCH_UNSUPPORTED_LANGUAGES']
    assert 'SERVER_BATCH_UNSUPPORTED_LANGUAGES' in set(env_reads((BACKEND_DIR / 'config/server_batch.py').read_text()))
    rollout = flags[rollout_name]
    assert names[rollout_name]['owner'] == rollout['owner'] == 'planscost'
    assert rollout['review_by'] == '2026-11-30'
    assert names[rollout_name]['review_by'] == rollout['extension']['until'] == '2026-12-06'
    assert rollout['kind'] == 'env'
    assert rollout['lifecycle'] == 'rollout'
    assert rollout_name in env_reads((BACKEND_DIR / 'config/server_batch.py').read_text(encoding='utf-8'))
    held = names['BATCH_HELD_DEAD_LETTER_ENABLED']
    assert held['owner'] == 'uicleanup / omi-lifecycle'
    assert held['review_by'] == '2026-12-06'
    assert flags['BATCH_HELD_DEAD_LETTER_ENABLED']['lifecycle'] == 'ops_kill'
    for name in sorted(HELPER_KILL_SWITCHES):
        entry = names[name]
        flag = flags[name]
        assert entry['registry'] == 'config/feature-flags.yaml'
        if name == 'BATCH_PIPELINE_PROTECTED_SHARE_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Pipeline / SCA-1894'
            assert entry['review_by'] == '2026-12-06'
        elif name == 'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED':
            assert entry['owner'] == flag['owner'] == 'batch-custody / lead2'
            assert entry['review_by'] == '2026-12-16'
        elif name == 'BATCH_PIPELINE_FRESH_GUARD_ENABLED':
            assert entry['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-13'
        elif name == 'BATCH_ORIGINAL_IDENTITY_EVIDENCE_ENABLED':
            assert entry['owner'] == flag['owner'] == 'q12-speaker-evidence'
            assert entry['review_by'] == '2026-12-06'
        elif name == 'PROJECTION_PRIVACY_REFUSAL_RESUME':
            assert entry['owner'] == 'omi-pipeline / refusal-resume'
            assert entry['review_by'] == '2026-12-06'
        elif name == 'PROJECTION_DRAIN_PRIVACY_BACKOFF':
            assert entry['owner'] == 'omi-pipeline / privblock'
            assert entry['review_by'] == '2026-12-06'
        elif name == 'PROJECTION_DRAIN_CLAIM_AWARE':
            assert entry['owner'] == 'two-lane lead'
            assert entry['review_by'] == '2026-12-05'
        elif name == 'PROJECTION_DRAIN_LIVE_TARGET_BACKOFF':
            assert entry['replaces'] == 'SYNC_BACKFILL_INFLIGHT_LIMIT'
            assert 'SYNC_BACKFILL_INFLIGHT_LIMIT' not in names
            assert data['retired']['SYNC_BACKFILL_INFLIGHT_LIMIT']['replaced_by'] == name
            assert entry['owner'] == 'omi-pipeline'
            assert entry['review_by'] == '2026-12-08'
        elif name.startswith('PUSHER_RECORD_CLOSE_') or name == 'PUSHER_RECORD_SEAL_WAKE_ENABLED':
            assert entry['owner'] == flag['owner'] == 'quality-12h/Q12-A'
            assert entry['review_by'] == '2026-12-15'
        elif name == 'BATCH_RESULT_PROTOCOL_GUARD_ENABLED':
            assert entry['owner'] == flag['owner'] == 'pipeline-driver'
            assert entry['review_by'] == '2026-12-17'
        elif name == 'BATCH_PIPELINE_DELIVERED_SHARE_ENABLED':
            assert entry['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-13'
        elif name == 'BATCH_PROJECTION_OUTBOX':
            assert entry['owner'] == flag['owner'] == 'omi-pipeline / lead2'
            assert entry['review_by'] == '2026-12-18'
        elif name == 'BATCH_PIPELINE_RETAINED_DIGEST_HOLD_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-19'
        elif name == 'CLOUD_ADMISSION_GATE_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-26'
        elif name == 'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-24'
        elif name == 'BATCH_PIPELINE_RETAINED_OPUS_DIGEST_TOLERANCE_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-28'
        elif name == 'SYNC_LEGACY_CONFLICT_WAIT_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2027-03-28'
        elif name == 'BATCH_SOURCE_RACER_UNSETTLED_LEDGER_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2027-01-15'
        elif name == 'BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Churn'
            assert entry['review_by'] == '2027-01-15'
        elif name in {
            'SUMMARY_PROJECTION_DEBT_ENABLED',
            'HOME_EMPTY_OUTPUT_NOISE',
            'EPISODE_COMPOSER_REUSE',
            'ENRICHMENT_AGE_GATE_UNPARK_ENABLED',
        }:
            assert entry['owner'] == 'refactor-lead'
            assert entry['review_by'] == '2026-12-10'
        elif name in {
            'HOME_SETTLED_EMPTY_WIRE_ENABLED',
        }:
            assert entry['owner'] == flag['owner'] == 'quality-lead'
            assert entry['review_by'] == '2026-12-15'
        elif name == 'MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS':
            assert entry['owner'] == flag['owner'] == 'quality-lead / q12-mcp-paging'
            assert entry['review_by'] == '2026-12-15'
        elif name == 'RECORD_INTAKE_EXTENDED_FRESH_ENABLED':
            assert entry['owner'] == flag['owner'] == 'Goal: Pipeline'
            assert entry['review_by'] == '2026-12-09'
        elif name.startswith('RECORD_'):
            assert entry['owner'] == 'q12-post-seal'
            assert entry['review_by'] == '2026-12-14'
        else:
            striped = name == 'BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED'
            assert entry['owner'] == ('omi-pipeline' if striped else 'rollout-meetings / occasion architecture')
            assert entry['review_by'] == ('2026-12-06' if striped else '2026-12-05')
        assert flag['kind'] == 'env'
        assert 'backend' in flag['surfaces']
        if name == 'BATCH_PIPELINE_PROTECTED_SHARE_ENABLED':
            assert flag['lifecycle'] == 'rollout'
            assert flag['fail'] == 'closed'
            assert flag['summary'].startswith('Default off')
            # The budget-only renewal does not extend the protected-share rollout.
            assert flag['extension']['until'] == '2026-11-30'
            assert 'separate lead' in flag['ramp']['expander']
            assert 'READY indexes' in flag['ramp']['cohorts'][1]
            assert 'FRESH' in flag['ramp']['clean_metric']
        elif name in {'RECORD_FRESH_MERGE_ENABLED', 'RECORD_NOTES_EAGER_ENABLED'}:
            # Image-only GKE rolls do not install an explicit false binding.
            assert flag['lifecycle'] == 'config_switch'
            assert flag['fail'] == 'closed'
            assert flag['summary'].startswith('Default off')
        elif name == 'MCP_CONVERSATION_FETCH_DEFAULT_MAX_SEGMENTS':
            assert flag['lifecycle'] == 'config_switch'
            assert flag['fail'] == 'open'
            assert '500' in flag['summary'] and '120' in flag['summary']
        elif name in {'CLOUD_ADMISSION_GATE_ENABLED', 'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED'}:
            assert flag['lifecycle'] == 'config_switch'
            assert flag['ramp']['done_by'] == entry['review_by']
            assert flag['fail'] == 'closed'
            assert flag['summary'].startswith('Default off')
        elif name.startswith('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED'):
            default = (
                'Default 100'
                if name.endswith('_SERVE_PERCENT')
                else 'Default empty' if name.endswith('_SERVE_UID_SHA256S') else 'Default off'
            )
            assert flag['lifecycle'] == 'rollout'
            assert flag['fail'] == 'closed'
            assert flag['summary'].startswith(default)
            assert flag['review_by'] == '2026-11-16'
            assert flag['ramp']['cohorts'][0].startswith('consenting owner account only')
            assert flag['ramp']['cohorts'][-1] == 'fleet only after clean owner and small-cohort windows'
            assert 'stranded live-producer tokens' in flag['ramp']['clean_metric']
            assert 'quality lead' in flag['ramp']['expander']
        else:
            assert flag['lifecycle'] == 'ops_kill'
            assert flag['fail'] == 'open'
            assert flag['summary'].startswith('Default on')


def _data(retired=None, **names):
    slots = sum(1 for entry in names.values() if 'seeded' in entry or 'replaces' in entry)
    return {'budget': slots, 'names': names, 'retired': retired or {}}


SEEDED = {'seeded': '2026-10-25'}
TODAY = datetime.date(2026, 10, 25)


def test_new_name_fails_unless_owned_or_swapped():
    read = {'A': ['x.py'], 'ZZ_FAKE': ['y.py']}
    assert any(p.startswith('ZZ_FAKE ') for p in problems(read, _data(A=SEEDED), TODAY))
    owned = {'owner': 'batch record lane', 'review_by': '2026-11-15'}
    assert problems(read, _data(A=SEEDED, ZZ_FAKE=owned), TODAY) == []
    swapped = {'ZZ_FAKE': ['y.py']}
    ledger = {'A': {'on': '2026-10-26', 'replaced_by': 'ZZ_FAKE'}}
    assert problems(swapped, _data(retired=ledger, ZZ_FAKE={'replaces': 'A'}), TODAY) == []


def test_a_slot_retired_earlier_cannot_be_reclaimed():
    # Luna r1 P2: after A left with no replacement (budget lowered), a later change may not add
    # {"replaces": "A"} and raise the budget back.
    read = {'B': ['x.py'], 'NEW': ['y.py']}
    ledger = {'A': {'on': '2026-10-26', 'replaced_by': None}}
    found = problems(read, _data(retired=ledger, B=SEEDED, NEW={'replaces': 'A'}), TODAY)
    assert found == [
        'NEW replaces A, but "retired" does not record A as replaced_by NEW; '
        'a slot can only transfer in the change that removes the old name'
    ]
    unrecorded = problems(read, _data(B=SEEDED, NEW={'replaces': 'A'}), TODAY)
    assert unrecorded and 'does not record A' in unrecorded[0]


def test_retired_ledger_stays_consistent():
    read = {'A': ['x.py']}
    assert problems(read, _data(retired={'A': {'on': '2026-10-26', 'replaced_by': None}}, A=SEEDED), TODAY)[0] == (
        'A is retired but still on the surface'
    )
    dangling = problems({}, _data(retired={'A': {'on': '2026-10-26', 'replaced_by': 'GONE'}}), TODAY)
    assert dangling == ['retired A names replacement GONE, which has no {"replaces": "A"} entry']


def test_removal_must_lower_the_budget():
    data = {'budget': 2, 'names': {'A': SEEDED}}
    assert problems({'A': ['x.py']}, data, TODAY) == [
        'budget is 2 but 1 seeded/replacement entries remain; set "budget" to 1'
    ]
    stale = problems({}, _data(A=SEEDED), TODAY)
    assert stale[0].startswith('A is no longer read in scope')


def test_exception_needs_owner_and_unexpired_review_by():
    read = {'B': ['x.py']}
    assert problems(read, _data(B={'owner': 'sync lane'}), TODAY)
    assert problems(read, _data(B={'review_by': '2026-12-01'}), TODAY)
    expired = problems(read, _data(B={'owner': 'sync lane', 'review_by': '2026-10-24'}), TODAY)
    assert expired and 'passed review_by' in expired[0]


def test_a_lapsed_review_by_does_not_fail_the_suite_without_a_date():
    # The committed-file test passes no date: a row that lapsed overnight must not turn every branch red.
    read = {'A': ['x.py'], 'B': ['y.py']}
    data = _data(A=SEEDED, B={'owner': 'sync lane', 'review_by': '2000-01-01'})
    assert problems(read, data) == []
    # Owner and a real date are still required without a clock.
    assert problems(read, _data(A=SEEDED, B={'owner': 'sync lane', 'review_by': 'soon'}))
    assert problems(read, _data(A=SEEDED, B={'review_by': '2000-01-01'}))


def test_deadlines_apply_only_to_changed_exceptions(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND_DIR.parent / '.github/scripts'))
    from check_flag_budget_deadlines import violations

    old = {'owner': 'sync', 'review_by': '2000-01-01'}
    before = {'untouched': old, 'edited': old, 'removed': old}
    after = {
        'untouched': dict(old),
        'edited': {**old, 'owner': 'batch'},
        'added': old,
        'due': {**old, 'review_by': TODAY.isoformat()},
    }
    errors = list(violations(before, after, TODAY))
    assert len(errors) == 2
    assert 'edited' in errors[0] and 'added' in errors[1]


def test_replacement_must_name_a_removed_name():
    read = {'A': ['x.py'], 'B': ['y.py']}
    found = problems(read, {'budget': 2, 'names': {'A': SEEDED, 'B': {'replaces': 'A'}}}, TODAY)
    assert found == ['B replaces A, which is still on the surface']


def test_budget_cannot_be_raised_past_the_seed():
    names = {f'N{i}': SEEDED for i in range(SEED_BUDGET + 1)}
    read = {name: ['x.py'] for name in names}
    assert any('exceeds the seeded budget' in p for p in problems(read, _data(**names), TODAY))


def test_scanner_resolves_aliases_and_module_constants(tmp_path):
    module = tmp_path / 'utils' / 'sync' / 'probe.py'
    module.parent.mkdir(parents=True)
    module.write_text(
        'import os\n'
        'from os import environ as env\n'
        'FLAG = "ZZ_CONST"\n'
        'a = os.getenv("ZZ_FAKE")\n'
        'b = env.get(FLAG)\n'
        'c = os.environ["ZZ_SUBSCRIPT"]\n'
        'd = os.getenv(key="ZZ_KEYWORD")\n'
        'e = env.get(key="ZZ_KEYWORD_GET", default="")\n'
    )
    assert scan(tmp_path) == {
        'ZZ_CONST': ['utils/sync/probe.py'],
        'ZZ_FAKE': ['utils/sync/probe.py'],
        'ZZ_KEYWORD': ['utils/sync/probe.py'],
        'ZZ_KEYWORD_GET': ['utils/sync/probe.py'],
        'ZZ_SUBSCRIPT': ['utils/sync/probe.py'],
    }


def test_changed_file_ci_selects_the_budget_for_every_scoped_path():
    from scripts.select_backend_unit_tests import FLAG_BUDGET_PREFIXES

    for pattern in SCOPE:
        stem = 'backend/' + pattern.split('*', 1)[0]
        assert stem.startswith(FLAG_BUDGET_PREFIXES), pattern
    assert 'backend/config/flag_budget.json'.startswith(FLAG_BUDGET_PREFIXES)


if __name__ == '__main__':
    inventory = scan()
    for env_name, files in inventory.items():
        print(f'{env_name}\t{", ".join(files)}')
    print(f'{len(inventory)} names in scope', file=sys.stderr)


def test_reconnect_dark_rollout_has_a_dated_release_ramp():
    root = Path(__file__).resolve().parents[3]
    budget = json.loads((root / 'backend/config/flag_budget.json').read_text())
    # Same safe semantics as safe_load; the C loader keeps this inside the fast-unit CPU budget.
    flags = yaml.load(
        (root / 'config/feature-flags.yaml').read_text(), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    )
    flag = next(item for item in flags['flags'] if item['key'] == 'LISTEN_BATCH_RECONNECT_ENABLED')
    assert flag['lifecycle'] == 'rollout'
    assert flag['fail'] == 'closed'
    assert flag['review_by'] == '2026-11-20'
    assert flag['extension']['until'] == '2026-11-23'
    # SCA-3850 extends the budget through the December 3 production-use review.
    assert budget['names'][flag['key']]['review_by'] == '2026-12-06'
    assert flag['ramp']['done_by'] == '2026-11-20'
    assert 'Release' in flag['ramp']['expander'] and 'Quality' in flag['ramp']['expander']

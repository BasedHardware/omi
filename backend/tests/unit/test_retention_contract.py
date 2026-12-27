"""The audio-bucket retention contract is self-consistent and still matches the code it cites.

11-01: a whole-bucket 7-day Delete on the batch staging bucket removed 161 failed_held sync uploads held 8+ days,
the only server copy. These tests make a rule like that, or a hold lengthened past its bucket, a failing check.
"""

import copy
import json
import re
from pathlib import Path

import pytest

from scripts import retention_contract as rc

BACKEND = Path(__file__).resolve().parents[2]
CONTRACT = rc.load()
BATCH = 'based-hardware-batch-pipeline-staging'
SYNC = 'omi-private-cloud-sync'


def delete(age, **condition):
    return {'action': {'type': 'Delete'}, 'condition': {'age': age, **condition}}


def bounded_verified():
    """A contract whose only bounds are numeric holds, so a test can see one floor without the kept-audio hold."""
    contract = copy.deepcopy(CONTRACT)
    contract['buckets'][BATCH]['holds'].remove('allowance_held')
    contract['holds']['batch_finalization_alarm']['control_verified'] = True
    contract['holds']['batch_finalization_alarm']['days'] = 53
    return contract


def test_every_bucket_names_known_holds_and_ceiling_sources():
    for bucket, spec in CONTRACT['buckets'].items():
        assert spec['protected_prefixes'], bucket
        for hold in spec['holds']:
            assert hold in CONTRACT['holds'], (bucket, hold)
        for source in spec.get('ceiling', {}).get('source', []):
            assert source in CONTRACT['ceiling_sources'], (bucket, source)


def test_bucket_env_names_are_the_ones_the_backend_reads():
    source = '\n'.join(p.read_text() for d in ('utils', 'scripts', 'config') for p in (BACKEND / d).rglob('*.py'))
    for bucket, spec in CONTRACT['buckets'].items():
        assert f"getenv('{spec['env']}'" in source, (bucket, spec['env'])


@pytest.mark.parametrize('name', [n for n, h in CONTRACT['holds'].items() if h.get('code')])
def test_cited_hold_constants_still_match_the_code(name):
    code = CONTRACT['holds'][name]['code']
    text = (BACKEND.parent / code['path']).read_text()
    assert re.search(code['pattern'], text, re.M), f'{name}: {code["path"]} changed; update the contract'


@pytest.mark.parametrize('prefix', ['raw-live/', 'chunks/', 'record-wal/'])
def test_no_age_delete_may_reach_a_users_stored_audio(prefix):
    rule = {'rule': [delete(3650, matchesPrefix=[prefix])]}
    assert rc.floor_violations(CONTRACT, SYNC, rule)


def test_batch_staging_age_covers_the_holds_once_verified():
    verified = copy.deepcopy(CONTRACT)
    verified['holds']['batch_finalization_alarm']['control_verified'] = True
    assert rc.required_days(verified, BATCH) is None  # Held audio is kept, so no age Delete is ever long enough.
    assert CONTRACT['batch_staging_coldline_age_days'] == 60
    assert CONTRACT['batch_staging_coldline_min_bytes'] == 131072
    assert 'max_age_days' not in CONTRACT['buckets'][BATCH]['ceiling']
    coldline_rule = {
        'rule': [
            {
                'action': {'type': 'SetStorageClass', 'storageClass': 'COLDLINE'},
                'condition': {
                    'age': CONTRACT['batch_staging_coldline_age_days'],
                    'matchesStorageClass': ['STANDARD', 'REGIONAL'],
                    'sizeAboveBytes': CONTRACT['batch_staging_coldline_min_bytes'],
                },
            }
        ]
    }
    assert rc.floor_violations(CONTRACT, BATCH, coldline_rule) == []
    assert rc.ceiling_findings(CONTRACT, BATCH, {'lifecycle': coldline_rule, 'soft_delete_seconds': '0'}) == []
    # GCS live JSON returns sizeAboveBytes as a string; missing or mismatched rules must report a ceiling finding.
    live_coldline = copy.deepcopy(coldline_rule)
    live_coldline['rule'][0]['condition']['sizeAboveBytes'] = str(CONTRACT['batch_staging_coldline_min_bytes'])
    assert rc.ceiling_findings(CONTRACT, BATCH, {'lifecycle': live_coldline, 'soft_delete_seconds': '0'}) == []
    assert rc.ceiling_findings(CONTRACT, BATCH, {'lifecycle': {'rule': []}, 'soft_delete_seconds': '0'}) == [
        'ceiling_coldline_transition'
    ]
    wrong_age = copy.deepcopy(coldline_rule)
    wrong_age['rule'][0]['condition']['age'] = 30
    assert rc.ceiling_findings(CONTRACT, BATCH, {'lifecycle': wrong_age, 'soft_delete_seconds': '0'}) == [
        'ceiling_coldline_transition'
    ]


def test_the_finalization_alarm_entry_is_davids_ruling():
    hold = CONTRACT['holds']['batch_finalization_alarm']
    assert (hold['decided_by'], hold['ruling'].split()[0]) == ('David', 'bus:6be2e1')
    assert hold['deadline'] is None and hold.get('ruling') != 'pending'
    assert hold['finalization_target_seconds'] == 30 * 60
    assert round(hold['days'] * 86400) == pytest.approx(hold['finalization_alarm_seconds'], abs=60)


@pytest.mark.parametrize('value', ['missing', None, 'yes', 1])
def test_a_named_control_counts_only_when_explicitly_verified(value):
    contract = bounded_verified()
    hold = contract['holds']['batch_finalization_alarm']
    if value == 'missing':
        del hold['control_verified']
    else:
        hold['control_verified'] = value
    assert rc.required_days(contract, BATCH) is None  # fails closed
    hold['control_verified'] = True
    assert rc.required_days(contract, BATCH) == 53 + CONTRACT['margin_days']


def test_an_unverified_alarm_leaves_the_hold_unbounded():
    # failed_held units never finalize: until an age-since-enqueue alarm covering them is verified, any age Delete
    # on batch staging can remove the only copy unseen (Luna #24349 r3).
    assert CONTRACT['holds']['batch_finalization_alarm']['control_verified'] is False
    held = rc.floor_violations(CONTRACT, BATCH, {'rule': [delete(30)]})
    assert held == [{'age': 30, 'required': None, 'pending': ['batch_finalization_alarm']}]
    # "Would a pending ruling fit?" never waives the unverified control (Luna #24349 r4).
    assert rc.required_days(CONTRACT, BATCH, accept_pending=True) is None
    assert rc.floor_violations(CONTRACT, BATCH, {'rule': [delete(30)]}, accept_pending=True) == held


def test_the_11_01_seven_day_rule_violates_the_floor_once_the_alarm_is_verified():
    verified = copy.deepcopy(CONTRACT)
    verified['holds']['batch_finalization_alarm']['control_verified'] = True
    # Verifying the alarm does not open the door: held audio is kept, so every age Delete still violates the floor.
    for age in (7, 30, 60, 365):
        assert rc.floor_violations(verified, BATCH, {'rule': [delete(age)]}) == [
            {'age': age, 'required': None, 'pending': []}
        ]
    bounded = bounded_verified()
    assert rc.floor_violations(bounded, BATCH, {'rule': [delete(7)]}) == [{'age': 7, 'required': 60, 'pending': []}]
    assert rc.floor_violations(bounded, BATCH, {'rule': [delete(60)]}) == []


def test_a_pending_ruling_is_unbounded_until_ruled():
    pending = bounded_verified()
    pending['holds']['batch_finalization_alarm'].update(ruling='pending', control_verified=True)
    held = rc.floor_violations(pending, BATCH, {'rule': [delete(30)]})
    assert held and held[0]['pending'] == ['batch_finalization_alarm']
    # Accepting the ruling applies its floor: day 30 is still short of day 60.
    assert rc.floor_violations(pending, BATCH, {'rule': [delete(30)]}, accept_pending=True) == [
        {'age': 30, 'required': 60.0, 'pending': []}
    ]
    assert rc.floor_violations(pending, BATCH, {'rule': [delete(60)]}, accept_pending=True) == []
    longer = bounded_verified()
    longer['holds']['batch_finalization_alarm'].update(days=60)
    assert rc.floor_violations(longer, BATCH, {'rule': [delete(60)]})  # lengthening a hold needs the bucket first


def test_declared_private_cloud_sync_lifecycle_keeps_source_audio_and_bounds_caches():
    declared = json.loads((BACKEND / 'deploy' / 'storage-lifecycle' / 'prod.json').read_text())
    assert declared['bucket'] == SYNC
    assert rc.floor_violations(CONTRACT, SYNC, declared['lifecycle']) == []
    metadata = {'lifecycle': declared['lifecycle'], 'soft_delete_seconds': '0', 'versioning': True}
    assert rc.ceiling_findings(CONTRACT, SYNC, metadata) == []


def test_source_audio_prefix_rejects_any_live_delete_but_allows_noncurrent_cleanup():
    for bad in (delete(365, matchesPrefix=['chunks/']), delete(365), delete(90, matchesPrefix=['chunks/x/'])):
        assert rc.floor_violations(CONTRACT, SYNC, {'rule': [bad]}), bad
    ok = {
        'rule': [
            delete(3, matchesPrefix=['merged/']),
            {
                'action': {'type': 'Delete'},
                'condition': {'isLive': False, 'numNewerVersions': 1, 'matchesPrefix': ['chunks/']},
            },
        ]
    }
    assert rc.floor_violations(CONTRACT, SYNC, ok) == []


@pytest.mark.parametrize(
    'condition,live_reachable',
    [
        ({'numNewerVersions': 0, 'matchesPrefix': ['chunks/']}, True),  # a live object has 0 newer versions
        ({'numNewerVersions': 1, 'matchesPrefix': ['chunks/']}, False),
        ({'isLive': False, 'matchesPrefix': ['chunks/']}, False),
        ({'noncurrentTimeBefore': '2026-01-01', 'matchesPrefix': ['chunks/']}, False),
        ({'daysSinceNoncurrentTime': 30, 'matchesPrefix': ['chunks/']}, False),
        ({'isLive': True, 'age': 400, 'matchesPrefix': ['chunks/']}, True),
    ],
)
def test_only_conditions_gcs_cannot_match_on_a_live_object_count_as_noncurrent(condition, live_reachable):
    rule = {'action': {'type': 'Delete'}, 'condition': condition}
    assert bool(rc.floor_violations(CONTRACT, SYNC, {'rule': [rule]})) is live_reachable


def test_a_narrowed_cache_rule_does_not_cover_the_prefix():
    narrowed = {
        'lifecycle': {
            'rule': [
                delete(3, matchesPrefix=['merged/']),
                delete(30, matchesPrefix=['playback/'], createdBefore='2026-01-01'),
                {'action': {'type': 'Delete'}, 'condition': {'isLive': False, 'numNewerVersions': 1}},
            ]
        },
        'soft_delete_seconds': '0',
        'versioning': True,
    }
    assert rc.ceiling_findings(CONTRACT, SYNC, narrowed) == ['ceiling_max_age:pending']


def test_ceilings_report_soft_delete_noncurrent_and_cache_age():
    live_sync = {
        'lifecycle': {'rule': [delete(30, matchesPrefix=['playback/'])]},
        'soft_delete_seconds': '0',
        'versioning': True,
    }
    # 11-02 live: merged/ and noncurrent rules frozen out of prod.
    assert rc.ceiling_findings(CONTRACT, SYNC, live_sync) == [
        'ceiling_noncurrent_unbounded:pending',
        'ceiling_max_age:pending',
    ]
    staging = {'lifecycle': {}, 'soft_delete_seconds': '604800', 'versioning': True}
    assert rc.ceiling_findings(CONTRACT, 'syncing-local', staging) == [
        'ceiling_soft_delete:pending',
        'ceiling_noncurrent_unbounded:pending',
    ]
    unknown = {'lifecycle': {}, 'soft_delete_seconds': None, 'versioning': False}
    assert rc.ceiling_findings(CONTRACT, 'omi-audio-derived-uc1', unknown) == ['ceiling_soft_delete_unknown']
    canonical = 'canonical-audio (BUCKET_CANONICAL_AUDIO, not provisioned)'
    assert rc.ceiling_findings(CONTRACT, canonical, {'soft_delete_seconds': '0', 'versioning': True}) == [
        'ceiling_versioning'
    ]


@pytest.mark.parametrize(
    'prefix', ['chunks/', 'chunks/unit/', 'raw-live/', 'raw-live/unit/', 'audio-outbox/', 'audio-outbox/unit/', '']
)
def test_live_voice_is_kept_until_user_deletion_on_ceiling_side(prefix):
    metadata = {
        'lifecycle': {'rule': [delete(3650, matchesPrefix=[prefix])]},
        'soft_delete_seconds': '0',
        'versioning': False,
    }
    assert 'ceiling_user_content_expiry' in rc.ceiling_findings(CONTRACT, SYNC, metadata)


def test_voice_ceiling_allows_noncurrent_cleanup_and_cache_expiry():
    metadata = {
        'lifecycle': {
            'rule': [
                delete(3, matchesPrefix=['merged/']),
                delete(30, matchesPrefix=['playback/']),
                delete(1, matchesPrefix=['chunks/'], isLive=False),
            ]
        },
        'soft_delete_seconds': '0',
        'versioning': False,
    }
    assert 'ceiling_user_content_expiry' not in rc.ceiling_findings(CONTRACT, SYNC, metadata)


def test_canonical_voice_ceiling_forbids_automatic_live_expiry():
    bucket = 'canonical-audio (BUCKET_CANONICAL_AUDIO, not provisioned)'
    metadata = {'lifecycle': {'rule': [delete(365)]}, 'soft_delete_seconds': '0', 'versioning': False}
    assert rc.ceiling_findings(CONTRACT, bucket, metadata) == ['ceiling_user_content_expiry']


def test_held_audio_is_kept_so_no_age_delete_may_reach_it():
    hold = CONTRACT['holds']['allowance_held']
    assert (hold['days'], hold['ruling']) == (None, 'issue:27930')
    assert not {'server_expiry_days', 'terminal_day'} & set(hold)
    assert 'event:ev-b0911b15627430e5ea3f' in hold['note']  # Names the ruling it supersedes.
    assert 'allowance_held' in CONTRACT['buckets'][BATCH]['holds']
    # The dev staging ceiling is 30 days, so this production hold stays off that bucket.
    dev = 'based-hardware-dev-batch-pipeline-staging'
    assert 'allowance_held' not in CONTRACT['buckets'][dev]['holds']
    verified = copy.deepcopy(CONTRACT)
    verified['holds']['batch_finalization_alarm']['control_verified'] = True
    assert rc.required_days(verified, BATCH) is None
    assert rc.floor_violations(verified, BATCH, {'rule': [delete(CONTRACT['batch_staging_delete_age_days'])]})


def test_runtime_lifecycle_matches_the_declared_production_contract():
    from utils.batch_pipeline.input_retention import LIFECYCLE_DAYS, TERMINAL_SECONDS, WARNING_SECONDS

    from config import batch_pipeline_retention as runtime

    assert runtime.LIFECYCLE_SECONDS == LIFECYCLE_DAYS * 86400
    assert LIFECYCLE_DAYS == runtime.LIFECYCLE_DAYS == CONTRACT['batch_staging_delete_age_days'] == 60
    assert WARNING_SECONDS == (LIFECYCLE_DAYS - 9) * 86400 == 51 * 86400
    assert TERMINAL_SECONDS == (LIFECYCLE_DAYS - 1) * 86400 == 59 * 86400
    assert 0 < WARNING_SECONDS < TERMINAL_SECONDS < LIFECYCLE_DAYS * 86400
    assert CONTRACT['batch_staging_coldline_age_days'] == LIFECYCLE_DAYS
    assert CONTRACT['buckets'][BATCH]['ceiling']['soft_delete_seconds_max'] == 0


@pytest.mark.parametrize('age', [0, 30, 58, 59, 59.0, True, None, float('nan'), float('inf')])
def test_runtime_input_terminal_floor_is_strict_even_with_short_verified_holds(age):
    from utils.batch_pipeline.input_retention import TERMINAL_SECONDS

    verified = bounded_verified()
    assert rc.required_days(verified, BATCH) == 60
    violations = rc.floor_violations(verified, BATCH, {'rule': [delete(age)]}, input_terminal_seconds=TERMINAL_SECONDS)
    assert len(violations) == 1 and violations[0]['strict'] is True
    assert violations[0]['required'] == TERMINAL_SECONDS / 86400


def test_runtime_input_floor_allows_day60_and_leaves_other_hold_fences_intact():
    from utils.batch_pipeline.input_retention import TERMINAL_SECONDS

    verified = bounded_verified()
    assert rc.floor_violations(verified, BATCH, {'rule': [delete(60)]}, input_terminal_seconds=TERMINAL_SECONDS) == []
    assert rc.floor_violations(CONTRACT, BATCH, {'rule': [delete(60)]}, input_terminal_seconds=TERMINAL_SECONDS)

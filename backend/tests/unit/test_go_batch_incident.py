"""The operator and controller must not reopen production Go intake accidentally."""

from copy import deepcopy

import pytest

from database import rollout_cohorts as store
from scripts.rollout import ramp_set
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.rollout.runtime_percent import write_ramp

RAMP = ('rollout_cohorts', '_ramp')
GO = store.GO_BATCH_BUCKET_PERCENT
ENTRY = '#29267 prod go-batch-bucket-percent revision=92 percent=1.0 actor=lead reason=resume\n'


@pytest.fixture
def db():
    client = StrictFirestore()
    client.rows[RAMP] = {
        'schema_version': 1,
        'revision': 92,
        'envs': {'prod': {'locked_by': 'lead', 'percents': {GO: 0}}},
    }
    return client


@pytest.fixture
def incident(tmp_path, monkeypatch):
    path = tmp_path / 'incident-29267.txt'
    monkeypatch.setattr(store, 'GO_BATCH_INCIDENT', path)
    return path


def write(db, percent=1, *, env='prod', revision=92, actor='lead', reason='resume'):
    return write_ramp(
        env,
        {'percents': {GO: percent}},
        expected_revision=revision,
        actor=actor,
        reason=reason,
        firestore_client=db,
    )


@pytest.mark.parametrize('actor', ['lead', 'ramp-controller'])
def test_held_in_production(db, actor):
    before = deepcopy(db.rows)
    with pytest.raises(store.RampDocumentError, match='29267'):
        write(db, 100, actor=actor)
    assert db.rows == before


@pytest.mark.parametrize('text', [None, '', ENTRY * 2, ENTRY.replace('#29267', '#1'), ENTRY.replace('prod', 'staging')])
def test_missing_or_invalid_file_blocks_even_the_first_grant(db, incident, text):
    del db.rows[RAMP]['envs']['prod']['percents'][GO]
    if text is not None:
        incident.write_text(text)
    with pytest.raises(store.RampDocumentError, match='29267'):
        write(db)
    assert db.rows[RAMP]['revision'] == 92


@pytest.mark.parametrize(
    'changes',
    [
        dict(percent=1.01),
        dict(actor='ramp-controller'),
        dict(reason='other'),
        dict(reason='resume accept_not_live:synthetic override'),
    ],
)
def test_approval_is_exact(db, incident, changes):
    incident.write_text(ENTRY)
    with pytest.raises(store.RampDocumentError, match='29267'):
        write(db, **changes)


def test_approval_is_consumed_by_revision_and_rollback_remains_possible(db, incident):
    incident.write_text(ENTRY)
    assert write(db) == 93
    assert db.rows[RAMP + ('history', '0000000093')]['after']['percents'][GO] == 1
    with pytest.raises(store.RampRevisionConflict):
        write(db)
    assert write(db, 0, revision=93) == 94
    with pytest.raises(store.RampDocumentError, match='29267'):
        write(db, revision=94)


def test_no_approval_needed_to_reduce_hold_or_test_elsewhere(db, incident):
    db.rows[RAMP]['envs']['prod']['percents'][GO] = 100
    assert write(db, 10) == 93
    assert write(db, 10, revision=93) == 94
    assert write(db, 0, revision=94) == 95
    assert write(db, 100, env='staging', revision=95) == 96


def test_operator_previews_and_applies_same_guard(db, incident, monkeypatch):
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setattr(store, 'read_ramp', lambda **kw: store.normalize_ramp_document(db.rows[RAMP]))
    monkeypatch.setattr(ramp_set.live_preflight, 'require', lambda *args: None)
    args = [
        '--env',
        'prod',
        '--percent',
        GO + '=1',
        '--actor',
        'lead',
        '--expected-revision',
        '92',
        '--reason',
        'resume',
    ]
    for flags in ([], ['--apply']):
        assert ramp_set.main(args + flags, client_factory=lambda **kw: db) == 2
        assert db.rows[RAMP]['revision'] == 92
    incident.write_text(ENTRY)
    stale = args.copy()
    stale[stale.index('92')] = '91'
    assert ramp_set.main(stale, client_factory=lambda **kw: db) == 3
    for flags in ([], ['--apply']):
        assert ramp_set.main(args + flags, client_factory=lambda **kw: db) == 0
    assert db.rows[RAMP]['revision'] == 93


def test_review_notes_survive_approval_without_allowing_a_second_directive(db, incident):
    notes = '# Keep the replay and handback evidence.\n# No draining 409s.\n'
    for body in [notes, notes + ENTRY + ENTRY, '#29267 prod go-batch-bucket-percent HOLD\n' + ENTRY, ENTRY + notes]:
        incident.write_text(body)
        with pytest.raises(store.RampDocumentError, match='29267'):
            write(db)
        assert db.rows[RAMP]['revision'] == 92
    incident.write_text(notes + ENTRY)
    assert write(db) == 93

"""Support reads of a fair-use event never return what the classifier wrote about a conversation."""

from types import SimpleNamespace

import pytest

import routers.fair_use_admin as fua

UID = 'synthetic-user'
SCORES = dict(misuse_score=0.8, usage_type='audiobook', confidence=0.9, model='fair_use', prompt_version='v2')
CASE = dict(case_ref='FU-1', previous_stage='none', new_stage='warning', admin_notes='checked')


@pytest.fixture(params=['user', 'case'])
def read(request, monkeypatch):
    """Store one event with this classifier output, then read it through a real endpoint."""

    def run(classifier):
        event = {**CASE, 'classifier': classifier}
        if request.param == 'user':
            monkeypatch.setattr(fua.fair_use_db, 'get_fair_use_state', lambda uid: {})
            monkeypatch.setattr(fua.fair_use_db, 'get_fair_use_events', lambda uid, limit: [event])
            monkeypatch.setattr(fua, 'get_rolling_speech_ms', lambda uid: {})
            [result] = fua.get_user_fair_use_detail(UID, admin_id='admin:test')['events']
        else:
            doc = SimpleNamespace(
                id='e1', to_dict=lambda: event, reference=SimpleNamespace(path=f'users/{UID}/fair_use_events/e1')
            )
            monkeypatch.setattr(fua, 'find_fair_use_case_snapshots', lambda case_ref: [doc])
            result = fua.lookup_case('FU-1', admin_id='admin:test')
            assert (result.pop('uid'), result.pop('event_id')) == (UID, 'e1')
        assert 'SECRET' not in str(result)
        classifier = result.pop('classifier')
        assert result == CASE
        return classifier

    return run


def test_only_ids_and_scores_are_returned(read):
    evidence = [
        dict(conversation_id='c1', title='SECRET title', reason='SECRET reason'),
        dict(conversation_id='c2', title='SECRET title', quote='SECRET words'),
    ]
    stored = dict(SCORES, evidence=evidence, reasoning='SECRET reasoning', summary='SECRET summary')
    assert read(stored) == dict(SCORES, evidence=[dict(conversation_id='c1'), dict(conversation_id='c2')])


@pytest.mark.parametrize(
    'evidence',
    [None, 'SECRET', ['SECRET'], [{'title': 'SECRET'}]]
    + [[{'conversation_id': id_}] for id_ in (None, 7, '', 'the SECRET talk', ['SECRET'])],
)
def test_malformed_evidence_is_left_out(read, evidence):
    assert read(dict(SCORES, evidence=evidence)) == dict(SCORES, evidence=[])


def test_malformed_classifier_is_left_out(read):
    assert read('SECRET') == dict(evidence=[])


def test_event_without_classifier_is_unchanged(read):
    assert read(None) is None

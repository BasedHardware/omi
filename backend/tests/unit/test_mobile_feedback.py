from __future__ import annotations

import pytest

from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from models.feedback import FeedbackSurface, FeedbackTargetKind, MobileFeedbackKind, MobileFeedbackRequest
from database import feedback as feedback_db


def test_mobile_feedback_request_rejects_cross_surface_reason():
    with pytest.raises(ValueError):
        MobileFeedbackRequest(
            feedback_id='f-1',
            kind=MobileFeedbackKind.summary_helpfulness,
            target_id='conversation-1',
            value=-1,
            reason='recording_missing_audio',
        )


def test_mobile_feedback_request_rejects_summary_recording_target_kind():
    with pytest.raises(ValueError):
        MobileFeedbackRequest(
            feedback_id='f-target-kind',
            kind=MobileFeedbackKind.summary_helpfulness,
            target_kind='recording',
            target_id='conversation-1',
            value=1,
        )


def test_idempotent_feedback_create_and_replay(monkeypatch):
    firestore = FakeFirestore()
    monkeypatch.setattr(feedback_db, 'get_firestore_client', lambda: firestore)

    first = feedback_db.record_feedback_event_idempotent(
        'uid-1',
        FeedbackSurface.recording_quality,
        FeedbackTargetKind.recording,
        'recording-1',
        -1,
        feedback_id='client-f-1',
        feedback_kind=MobileFeedbackKind.recording_quality,
        reason='recording_missing_audio',
        app_version='1.2.3',
        app_build='123',
        platform='ios',
    )
    replay = feedback_db.record_feedback_event_idempotent(
        'uid-1',
        FeedbackSurface.recording_quality,
        FeedbackTargetKind.recording,
        'recording-1',
        -1,
        feedback_id='client-f-1',
        feedback_kind=MobileFeedbackKind.recording_quality,
        reason='recording_missing_audio',
        app_version='1.2.3',
        app_build='123',
        platform='ios',
    )
    assert first[1] is True
    assert replay == (first[0], False)
    assert len(firestore.docs) == 1


def test_idempotent_feedback_normalizes_whitespace_comment_on_create_and_replay(monkeypatch):
    firestore = FakeFirestore()
    monkeypatch.setattr(feedback_db, 'get_firestore_client', lambda: firestore)

    first = feedback_db.record_feedback_event_idempotent(
        'uid-1',
        FeedbackSurface.conversation_summary,
        FeedbackTargetKind.conversation,
        'conversation-1',
        -1,
        feedback_id='client-f-whitespace',
        feedback_kind=MobileFeedbackKind.summary_helpfulness,
        comment='   ',
    )
    replay = feedback_db.record_feedback_event_idempotent(
        'uid-1',
        FeedbackSurface.conversation_summary,
        FeedbackTargetKind.conversation,
        'conversation-1',
        -1,
        feedback_id='client-f-whitespace',
        feedback_kind=MobileFeedbackKind.summary_helpfulness,
        comment='   ',
    )
    assert first[1] is True
    assert replay == (first[0], False)
    assert 'comment' not in next(iter(firestore.docs.values()))


def test_idempotency_key_cannot_change_target_or_value(monkeypatch):
    firestore = FakeFirestore()
    monkeypatch.setattr(feedback_db, 'get_firestore_client', lambda: firestore)
    kwargs = dict(
        uid='uid-1',
        surface=FeedbackSurface.conversation_summary,
        target_kind=FeedbackTargetKind.conversation,
        value=1,
        feedback_id='client-f-2',
    )
    feedback_db.record_feedback_event_idempotent(target_id='conversation-1', **kwargs)
    with pytest.raises(feedback_db.FeedbackIdempotencyConflict):
        feedback_db.record_feedback_event_idempotent(target_id='conversation-2', **kwargs)


def test_legacy_best_effort_writer_still_accepts_new_metadata(monkeypatch):
    firestore = FakeFirestore()
    monkeypatch.setattr(feedback_db, 'get_firestore_client', lambda: firestore)
    event_id = feedback_db.record_feedback_event(
        'uid-1',
        FeedbackSurface.conversation_summary,
        FeedbackTargetKind.conversation,
        'conversation-1',
        -1,
        reason='summary_inaccurate',
        feedback_kind=MobileFeedbackKind.summary_helpfulness,
        backend_release='release-1',
        model_name='summary-model',
    )
    assert event_id is not None
    row = next(iter(firestore.docs.values()))
    assert row['feedback_kind'] == 'summary_helpfulness'
    assert row['backend_release'] == 'release-1'
    assert row['model_name'] == 'summary-model'

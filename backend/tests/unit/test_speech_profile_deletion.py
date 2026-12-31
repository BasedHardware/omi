"""Regression tests for dropping a person's teaching profile with its sample (#5084).

The original bug lived in `delete_extra_speech_profile_sample`: the audio blob was
removed while the stored Firestore profile (speech_samples / speaker_embedding /
speech_sample_source) survived, so tagging that person later never rebuilt it.
"""

import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")

from utils.speech_profile_deletion import teaching_segment_ids_for_deleted_sample


# ---------------------------------------------------------------------------
# helper: teaching_segment_ids_for_deleted_sample
# ---------------------------------------------------------------------------
def test_deleted_sample_clears_the_teaching_segments_from_that_conversation():
    person = {'speech_sample_source': {'conversation_id': 'conv-1', 'segment_ids': ['s1', 's2']}}

    assert teaching_segment_ids_for_deleted_sample(person, 'conv-1') == ['s1', 's2']


def test_deleted_sample_from_another_conversation_keeps_the_profile():
    person = {'speech_sample_source': {'conversation_id': 'conv-1', 'segment_ids': ['s1']}}

    assert teaching_segment_ids_for_deleted_sample(person, 'conv-2') == []


def test_missing_person_or_source_does_not_clear_a_profile():
    assert teaching_segment_ids_for_deleted_sample(None, 'conv-1') == []
    assert teaching_segment_ids_for_deleted_sample({}, 'conv-1') == []
    assert teaching_segment_ids_for_deleted_sample({'speech_sample_source': {}}, '') == []

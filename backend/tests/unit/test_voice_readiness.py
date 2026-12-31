"""Readiness derives from usable stored evidence, never an enrollment promise."""

import pytest
from models.other import Person


@pytest.mark.parametrize(
    'evidence,expected',
    [
        ({}, 'unknown'),
        ({'speech_samples': []}, 'not_learned'),
        ({'speech_samples': ['s']}, 'unknown'),
        ({'speech_samples': ['s'], 'speech_samples_version': 2, 'speaker_embedding': [1, 0]}, 'unknown'),
        ({'speech_samples': ['s'], 'speech_samples_version': 3}, 'saved_sample_awaiting_embedding'),
        ({'speech_samples': ['s'], 'speech_samples_version': 3, 'speaker_embedding': [1, 0]}, 'ready'),
        ({'speech_samples': ['s'], 'speech_samples_version': 3, 'speaker_embedding': [0, 0]}, 'unknown'),
        ({'speech_samples': ['s'], 'speech_samples_version': 3, 'speaker_embedding': [float('nan')]}, 'unknown'),
        ({'speech_samples': ['s'], 'speech_samples_version': 3, 'speaker_embedding': ['1']}, 'unknown'),
        (
            {
                'speech_samples': [],
                'speech_samples_version': 3,
                'speaker_embedding': [1, 0],
                'voice_readiness': 'ready',
            },
            'not_learned',
        ),
    ],
)
def test_readiness(evidence, expected):
    person = Person(id='synthetic', name='Test', **evidence)
    assert person.voice_readiness == expected
    assert 'speaker_embedding' not in person.model_dump()

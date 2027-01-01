"""Exercise the production grouper without a GPU or model imports."""

from copy import deepcopy
from pathlib import Path

import pytest

from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.projection_segments import projection_segments


@pytest.mark.parametrize(
    ('provider', 'expected'),
    [
        ('cohere2', ['東京です。次', '你好，世界 hello world 한국어 테스트']),
        ('parakeet', ['東京です。次', '你好，世界 hello world 한국어 테스트']),
    ],
)
def test_projection_preserves_clocks_and_speaker_boundaries(provider, expected):
    item = WorkItem('unit', 'owner', 0, 'memory:audio', 14, Priority.FRESH)
    binding = ProjectionBinding(
        'owner', 'job', 'content', ('unit',), private_cloud_sync_enabled=True, record_origin=True
    )
    tokens = '東 京 で す。 次 你 好， 世 界 hello world 한국어 테스트'.split()
    words = [{'word': text, 'timestamp': [i + 0.25, i + 0.75]} for i, text in enumerate(tokens)]
    original = deepcopy(words)
    payload = {
        'audio_seconds': 14,
        'words_provider': provider,
        'words': words,
        'diarization': {
            'turns': [
                {'start': 0, 'end': 5, 'speaker': 'SPEAKER_00'},
                {'start': 5, 'end': 14, 'speaker': 'SPEAKER_01'},
            ]
        },
    }
    owners = {}
    segments = projection_segments(item, binding, payload, owners=owners)
    assert [segment.text for segment in segments] == expected
    assert [(segment.start, segment.end) for segment in segments] == [(0.25, 4.75), (5.25, 12.75)]
    assert owners == {i: int(i >= 5) for i in range(len(tokens))}
    assert words == original


CASES = Path(__file__).resolve().parents[3] / 'backend-go/internal/batch/rules/testdata/assign_join.tsv'


def _load_shared_cases():
    with open(CASES, encoding='utf-8') as stream:
        return stream.read().splitlines()


@pytest.mark.parametrize('case', _load_shared_cases())
def test_shared_assignment_cases(case):
    tokens, expected = case.split('\t')
    words = [{'word': word, 'timestamp': [i * 0.1, i * 0.1 + 0.1]} for i, word in enumerate(tokens.split('|'))]
    item = WorkItem('unit', 'owner', 0, 'memory:audio', 60, Priority.FRESH)
    binding = ProjectionBinding(
        'owner', 'job', 'content', ('unit',), private_cloud_sync_enabled=True, record_origin=True
    )
    payload = {
        'audio_seconds': 60,
        'words': words,
        'diarization': {'turns': [{'start': 0, 'end': 60, 'speaker': 'SPEAKER_00'}]},
    }
    assert [s.text for s in projection_segments(item, binding, payload)] == [expected]

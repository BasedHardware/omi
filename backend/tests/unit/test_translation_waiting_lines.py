"""A short line without a full stop is translated once nothing more can be added to it."""

import asyncio

import pytest

from config.translation import TranslationProvider
from models.transcript_segment import TranscriptSegment
from tests.unit.translation_test_support import FakeProvider, build_service, translations
from utils.translation_coordinator import TranslationCoordinator

SPANISH = 'mañana vamos a la playa con toda la familia temprano'
ENGLISH = 'That sounds great, I will bring the food for everyone.'


def _segment(segment_id, text, speaker):
    return TranscriptSegment(id=segment_id, text=text, speaker=speaker, is_user=False, start=0, end=1)


def _coordinator(received):
    provider = FakeProvider(
        TranslationProvider.luna, [translations(('Tomorrow we go to the beach early with the family', 'es'))]
    )
    service, _ = build_service({TranslationProvider.luna: provider})

    async def on_ready(segment_id, text, _detected, _conversation_id):
        received.append((segment_id, text))

    return TranslationCoordinator('en', service, on_ready), provider


def _run(steps, *, flush):
    received = []
    coordinator, provider = _coordinator(received)

    async def scenario():
        for step in steps:
            await coordinator.observe([_segment(*step)], [], 'c1')
        queued = [entry[0] for entry in coordinator._batch_buffer]
        coordinator._cancel_batch_timer()
        if flush:
            await coordinator.flush()
        return queued

    return asyncio.run(scenario()), received, provider


def test_line_is_sent_when_the_next_person_speaks():
    queued, _, _ = _run([('s1', SPANISH, 'SPEAKER_00'), ('s2', ENGLISH, 'SPEAKER_01')], flush=False)

    assert queued == ['s1']


def test_line_is_sent_when_the_session_ends():
    queued, received, provider = _run([('s1', SPANISH, 'SPEAKER_00')], flush=True)

    assert queued == []
    assert received == [('s1', 'Tomorrow we go to the beach early with the family')]
    assert len(provider.calls) == 1


@pytest.mark.parametrize('second', [('s1', SPANISH, 'SPEAKER_00'), ('s2', ENGLISH, 'SPEAKER_00')])
def test_line_keeps_waiting_while_the_same_person_speaks(second):
    queued, _, _ = _run([('s1', SPANISH, 'SPEAKER_00'), second], flush=False)

    assert queued == []


def test_target_language_line_is_not_sent():
    _, received, provider = _run([('s1', 'we are going to the beach with the family', 'SPEAKER_00')], flush=True)

    assert received == [] and provider.calls == []

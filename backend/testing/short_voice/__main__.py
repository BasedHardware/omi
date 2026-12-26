"""Print what the speech check finds in every clip and what the person gets. The supplier is a fake."""

import os
from unittest.mock import patch

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_generated_clips_only_00000000')

from testing.short_voice.clips import RATE, nothing_said, short_answers
from utils import chat
from utils.stt.vad import linear16_speech_seconds

CREDIT = 'ご視聴ありがとうございました'
OTHER = 'はい、そうです。'


def answer(pcm: bytes, supplier_text: str) -> str:
    """Transcribe one clip with a supplier that always answers ``supplier_text``."""
    words = [{'timestamp': [0.0, 0.5], 'speaker': 'SPEAKER_00', 'text': supplier_text}]
    with patch.object(chat, 'prerecorded_from_bytes', return_value=(words, 'ja')):
        return chat.transcribe_pcm_bytes(pcm, 'invented-user', language='multi', sample_rate=RATE)[0] or ''


def main() -> None:
    print(f'{"nothing was said":28} {"speech":>7}  {"before":18} {"after: credit line":19} after: other words')
    for clip in nothing_said():
        seconds = linear16_speech_seconds(clip.pcm, sample_rate=RATE, channels=1)
        credit, other = (
            'invented words' if answer(clip.pcm, text) else "didn't catch that" for text in (CREDIT, OTHER)
        )
        before = 'invented words' if seconds else "didn't catch that"
        print(f'{clip.name:28} {seconds:6.2f}s  {before:18} {credit:19} {other}')
    print(f'\n{"a real answer":28} {"speech":>7}  {"before":18} after')
    for clip in short_answers():
        seconds = linear16_speech_seconds(clip.pcm, sample_rate=RATE, channels=1)
        before = 'transcribed' if seconds else "didn't catch that"
        after = 'transcribed' if answer(clip.pcm, 'the answer') else "didn't catch that"
        print(f'{clip.name:28} {seconds:6.2f}s  {before:18} {after}')


if __name__ == '__main__':
    main()

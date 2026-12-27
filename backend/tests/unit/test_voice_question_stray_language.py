"""A voice question holding only room noise must not become a chat turn in a language the user never speaks.

Strict VAD can let a noisy clip through, and the auto-detecting recognizer then answers with a stock
word in an unrelated language. The route tests drive the real ``/v2/voice-messages`` stream with that
transcript; only speech-to-text, storage and the answer model are replaced.
"""

import io
import json
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from config.stt_provider_policy import MODULATE_SUPPORTED_LANGUAGES
from tests.unit.test_chat_stream_error_fallback import _cleanup, _make_client
from tests.unit.test_voice_message_lead_agent import _Attempt
from utils.stt.stray_language import SCRIPT_LANGUAGES, stray_fragment_languages, written_languages


@pytest.fixture
def ask():
    """Post one voice question without a language, as the phone does; returns the stream's frames."""
    client, router_module, chat_utils, chat_db, saved = _make_client()
    try:
        router_module.resolve_lead_agent = MagicMock(return_value=None)
        router_module.retrieve_file_paths = MagicMock(return_value=['/tmp/upload.wav'])
        router_module.decode_files_to_wav = MagicMock(return_value=['/tmp/decoded.wav'])
        router_module.TranscriptionAttempt = lambda **_: _Attempt()
        chat_db.add_message = MagicMock()
        sys.modules['database.voice_chat_wake'].publish_voice_message = AsyncMock(return_value=True)
        answered = []

        async def omi_answer(*args, **kwargs):
            answered.append(args)
            kwargs['callback_data']['answer'] = 'omi answer'
            yield None

        chat_utils.execute_graph_chat_stream = omi_answer

        def post(transcript, *, primary='en', learned=(), history=(), language=None):
            chat_utils.transcribe_voice_message_segment = MagicMock(return_value=(transcript, 'multi'))
            chat_utils.user_db.get_user_language_preference = MagicMock(return_value=primary)
            chat_utils.user_db.get_user_transcription_preferences = MagicMock(return_value={})
            chat_utils.get_live_language_sessions = (
                MagicMock(side_effect=learned) if isinstance(learned, Exception) else MagicMock(return_value=learned)
            )
            chat_db.get_messages = MagicMock(
                return_value=[{'sender': sender, 'text': text} for sender, text in history],
            )
            response = client.post(
                '/v2/voice-messages',
                files=[('files', ('a.wav', io.BytesIO(b'\0' * 100), 'audio/wav'))],
                data={'language': language} if language else {},
            )
            assert response.status_code == 200
            return [tuple(frame.split(': ', 1)) for frame in response.text.split('\n\n') if frame]

        post.router, post.chat, post.chat_db, post.answered = router_module, chat_utils, chat_db, answered
        yield post
    finally:
        _cleanup(saved)


@pytest.mark.parametrize(
    'transcript', ['はい。', 'えー。', 'うーん。', '何？', 'うん。 うん。', '嗯。', '네.', 'Да, да.', 'ครับ']
)
def test_room_noise_in_an_unspoken_language_ends_as_no_speech(ask, transcript):
    frames = ask(transcript)

    assert [name for name, _ in frames] == ['error']
    payload = json.loads(frames[0][1])
    assert (payload['error'], payload['outcome'], payload['retryable']) == ('no_speech', 'expected_silence', True)
    assert ask.answered == []
    ask.chat_db.add_message.assert_not_called()
    ask.router.llm_usage_db.record_chat_quota_question.assert_not_called()


@pytest.mark.parametrize(
    'transcript, options',
    [
        # The user's own language, and Latin text whatever the recognizer called it.
        ('はい。', {'primary': 'ja'}),
        ('Да.', {'primary': 'ru'}),
        ('Yes.', {}),
        ('Oui.', {}),
        # A short calculation or time question is not a stock word, regardless of digit script.
        ('1+1等于几？', {}),
        ('۳ ساعت؟', {}),
        ('２時？', {}),
        ('Yes.', {'primary': 'ja'}),
        # A real question in another language is longer than a fragment.
        ('明日の予定を教えてください。', {}),
        ('Какая сегодня погода?', {}),
        ('今天天气怎么样？', {}),
        ('明天有什么安排？', {}),
        ('现在几点？', {}),
        ('今日の予定は？', {}),
        ('今何時ですか', {}),
        ('오늘 일정은?', {}),
        ('กี่โมงแล้ว', {}),
        ('מה השעה?', {}),
        ('كم الساعة؟', {}),
        # The user does speak it: live recordings, or what they wrote or said in chat before.
        ('何時？', {'learned': [{'en': 12, 'ja': 9}]}),
        ('何時？', {'history': [('ai', 'Sure.'), ('human', '明日の会議は何時からですか')]}),
        ('几点了？', {'history': [('human', '现在几点？'), ('human', '今天天气怎么样？')]}),
        # The same longer message can show more than one language, in either order.
        ('はい。', {'history': [('human', '明日の会議は何時からですか？ Во сколько завтра встреча?')]}),
        ('Да.', {'history': [('human', '明日の会議は何時からですか？ Во сколько завтра встреча?')]}),
        # The caller declared the language.
        ('はい。', {'language': 'ja'}),
        # No single language to compare with.
        ('はい。', {'primary': ''}),
        ('はい。', {'primary': 'multi'}),
    ],
)
def test_real_questions_are_still_answered(ask, transcript, options):
    frames = ask(transcript, **options)

    assert [name for name, _ in frames] == ['message', 'done']
    assert len(ask.answered) == 1


def test_a_failed_language_lookup_keeps_the_question_and_is_counted(ask):
    frames = ask('はい。', learned=RuntimeError('unavailable'))

    assert [name for name, _ in frames] == ['message', 'done']
    ask.chat.record_fallback.assert_called_once()
    assert ask.chat.record_fallback.call_args.kwargs['outcome'] == 'degraded'


def test_earlier_noise_turns_do_not_count_as_speaking_the_language(ask):
    history = [
        ('human', 'はい。'),
        ('ai', 'こんにちは。Omiの接続方法をご案内します。'),
        ('human', 'What is on my calendar?'),
    ]

    assert [name for name, _ in ask('うん。', history=history)] == ['error']


@pytest.mark.parametrize('transcript', ['What is on my calendar?', '1+1等于几？'])
def test_an_ordinary_question_costs_no_language_lookup(ask, transcript):
    ask(transcript)

    ask.chat.get_live_language_sessions.assert_not_called()
    ask.chat_db.get_messages.assert_called_once()  # the answer's own history read


def test_script_language_rules():
    assert stray_fragment_languages('はい') == {'ja'}
    assert stray_fragment_languages('даあ') == frozenset()  # a mixed-script fragment has no single language
    assert stray_fragment_languages('待って') == {'ja'}  # Han narrowed by kana
    assert stray_fragment_languages('好的') == {'ja', 'yue', 'zh'}
    assert stray_fragment_languages('コーヒ') == {'ja'}
    assert stray_fragment_languages('Спасибо') >= {'ru', 'uk'}
    for kept in ('', '...', '12', 'OK', 'OK はい', 'はい うん', 'コーヒー', 'Что это', '今日の予定を教えてください'):
        assert stray_fragment_languages(kept) == frozenset()
    assert written_languages('Omiで今日の予定を教えて') == {'ja'}
    assert written_languages('What is on my calendar?') == frozenset()


def test_every_language_written_outside_latin_script_is_known():
    """A missing language would make its own speakers' short questions look foreign."""
    latin = set(
        'af az bs ca cs cy da de en es et eu fi fr gl hr hu id it lt lv ms nl no pl pt ro sk sl sq sv sw tl tr vi'.split()
    )
    known = frozenset().union(*SCRIPT_LANGUAGES.values())
    assert MODULATE_SUPPORTED_LANGUAGES - {'multi'} - latin <= known
    # Languages in everyday use in a second listed script.
    for language, scripts in {
        'pa': ('Gurmukhi', 'Arabic'),
        'kk': ('Cyrillic', 'Arabic'),
        'az': ('Cyrillic', 'Arabic'),
    }.items():
        assert all(language in SCRIPT_LANGUAGES[script] for script in scripts)

"""A press by accident must not become a chat turn in a language the user never speaks.

Strict VAD can let a noisy clip through, and the auto-detecting recognizer then writes words in an unrelated
language. It does the same to a short question in the user's own language. The route tests drive the real
``/v2/voice-messages`` stream with such transcripts; only speech-to-text, the amount of speech, storage and
the answer model are replaced.
"""

import base64
import io
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from config.stt_provider_policy import MODULATE_SUPPORTED_LANGUAGES
from tests.unit.test_chat_stream_error_fallback import _cleanup, _make_client
from tests.unit.test_voice_message_lead_agent import _Attempt
from utils.stt.stray_language import (
    SCRIPT_LANGUAGES,
    fits_speech,
    in_other_script,
    is_only_sounds,
    question_languages,
    stray_fragment_languages,
    written_languages,
)


@pytest.fixture
def ask(tmp_path):
    """Post one voice question without a language, as the phone does; returns the stream's frames."""
    client, router_module, chat_utils, chat_db, saved = _make_client()
    clip = tmp_path / 'decoded.wav'
    workers = ThreadPoolExecutor(max_workers=1)
    try:
        router_module.resolve_lead_agent = MagicMock(return_value=None)
        router_module.retrieve_file_paths = lambda *_: ['/tmp/upload.wav']
        router_module.decode_files_to_wav = lambda *_: [str(clip)]
        router_module.TranscriptionAttempt = lambda **_: _Attempt()
        chat_db.add_message = MagicMock()
        sys.modules['database.voice_chat_wake'].publish_voice_message = AsyncMock(return_value=True)
        answered = []

        async def omi_answer(*args, **kwargs):
            answered.append(args)
            kwargs['callback_data']['answer'] = 'omi answer'
            yield None

        chat_utils.execute_graph_chat_stream = omi_answer
        chat_utils.submit_with_context = lambda _, work, *args: workers.submit(work, *args)

        def post(
            transcript,
            *,
            primary='en',
            learned=(),
            history=(),
            language=None,
            reported='multi',
            speech=1.0,
            again='',
            service=('modulate', 'multi', 'velma-2')
        ):
            clip.write_bytes(b'clip')  # the route removes it after each question
            chat_utils.transcribe_voice_message_segment = MagicMock(return_value=(transcript, reported))
            chat_utils.strict_speech_seconds = MagicMock(return_value=speech)
            chat_utils.modulate_prerecorded_from_bytes = MagicMock(
                **({'side_effect': again} if isinstance(again, Exception) else {'return_value': again})
            )
            chat_utils.postprocess_words = lambda words, _: [SimpleNamespace(text=words)] if words else []
            chat_utils.get_prerecorded_service = MagicMock(return_value=service)
            chat_utils.user_db.get_user_language_preference = MagicMock(return_value=primary)
            chat_utils.user_db.get_user_transcription_preferences = MagicMock(return_value={})
            chat_utils.get_live_language_sessions = (
                MagicMock(side_effect=learned) if isinstance(learned, Exception) else MagicMock(return_value=learned)
            )
            chat_db.get_messages = MagicMock(
                return_value=[{'sender': row[0], 'text': row[1], **(row[2] if row[2:] else {})} for row in history],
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
        workers.shutdown(wait=False)
        _cleanup(saved)


def asked(frames):
    """The question the chat turn was made of, or None when the stream ended as no speech."""
    if [name for name, _ in frames] == ['error']:
        payload = json.loads(frames[0][1])
        assert (payload['error'], payload['outcome'], payload['retryable']) == ('no_speech', 'expected_silence', True)
        return None
    assert [name for name, _ in frames] == ['message', 'done']
    return json.loads(base64.b64decode(frames[0][1]))['text']


@pytest.mark.parametrize(
    'transcript', ['はい。', 'えー。', 'うーん。', '何？', 'うん。 うん。', '嗯。', '네.', 'Да, да.', 'ครับ']
)
def test_room_noise_in_an_unspoken_language_ends_as_no_speech(ask, transcript):
    assert asked(ask(transcript)) is None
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
        ('何時？', {'learned': [{'en': 12, 'ja': 9}] * 3}),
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
    assert asked(ask(transcript, **options)) == transcript
    assert len(ask.answered) == 1


def test_a_failed_language_lookup_keeps_the_question_and_is_counted(ask):
    assert asked(ask('はい。', learned=RuntimeError('unavailable'))) == 'はい。'
    ask.chat.record_fallback.assert_called_once()
    assert ask.chat.record_fallback.call_args.kwargs['outcome'] == 'degraded'


def test_earlier_noise_turns_do_not_count_as_speaking_the_language(ask):
    history = [
        ('human', 'はい。'),
        ('ai', 'こんにちは。Omiの接続方法をご案内します。'),
        ('human', 'What is on my calendar?'),
    ]

    assert asked(ask('うん。', history=history)) is None


@pytest.mark.parametrize(
    'transcript',
    ['ピッ。', 'ハハハハ!', 'フフフフ。', 'どうぞ。', 'よかったら気にしないな。', '听得见吗？', 'ピッ ピピッ'],
)
@pytest.mark.parametrize('speech', [0.03, 0.2, 0.58])
def test_words_heard_in_almost_no_speech_are_noise_whatever_their_length(ask, transcript, speech):
    assert asked(ask(transcript, speech=speech)) is None
    assert ask.answered == []
    ask.chat_db.add_message.assert_not_called()


@pytest.mark.parametrize('sound', ['Oh.', 'Cough.', 'Hmm.', 'Um, um.', 'Ha ha ha!', '・', '...'])
def test_a_sound_is_not_a_question(ask, sound):
    assert asked(ask(sound, speech=0.2)) is None
    assert asked(ask(sound, speech=0.6)) == sound  # long enough to have been said


@pytest.mark.parametrize('transcript', ['Yes.', 'Stop.', 'Oh no', 'Sí', 'Oui.', '12', 'You'])
def test_a_short_word_the_user_may_have_said_is_answered(ask, transcript):
    assert asked(ask(transcript, speech=0.03, reported='en')) == transcript


@pytest.mark.parametrize(
    'evidence',
    [
        {'learned': [{'ja': 40}]},  # one recording: a television, a guest
        {'learned': [{'en': 9, 'ja': 1}] * 2},
        {'history': [('human', '明日の会議は何時からですか', {'server_input_source': 'voice_upload'})]},
        {'history': [('ai', '明日の会議は何時からですか')]},
    ],
)
def test_noise_cannot_teach_the_check_a_language(ask, evidence):
    assert asked(ask('ハハハハ!', speech=0.1, **evidence)) is None


@pytest.mark.parametrize('primary', ['', 'multi'])
def test_without_a_declared_language_only_the_faintest_noise_is_dropped(ask, primary):
    assert asked(ask('ピッ。', primary=primary, speech=0.03)) is None
    assert asked(ask('はい。', primary=primary, speech=0.03, learned=[{'ja': 4}] * 3)) == 'はい。'
    assert asked(ask('はい。', primary=primary, speech=0.29)) == 'はい。'


@pytest.mark.parametrize(
    'primary, transcript, reported, again',
    [
        ('es', '给我点意思。', 'zh', '¿Qué hora es?'),
        ('de', 'ないんじゃんけ。', 'ja', 'Nein, danke.'),
        ('it-IT', '¿Qué ore son?', 'es', 'Che ore sono?'),
        ('fr', 'gently.', 'zh', 'Qui a appelé ?'),
        ('zh', 'どうぞ。', 'ja', '现在几点？'),
    ],
)
def test_a_question_put_in_the_wrong_language_is_heard_in_the_users_own(ask, primary, transcript, reported, again):
    assert asked(ask(transcript, primary=primary, reported=reported, speech=0.7, again=again)) == again
    call = ask.chat.modulate_prerecorded_from_bytes.call_args
    assert call.args == (b'clip',)
    assert call.kwargs == {'diarize': False, 'spoken_language': primary}


@pytest.mark.parametrize(
    'again',
    ['', '...', 'Hm.', 'Das ist ein sehr guter Punkt. Das ist ein sehr guter Punkt.', RuntimeError('unavailable')],
)
def test_without_a_usable_second_hearing_the_user_is_asked_to_repeat(ask, again):
    assert asked(ask('ウェハッ!', primary='de', speech=0.7, again=again)) is None
    # Latin text may be a name or a language the user does speak.
    assert asked(ask('Che Dico Pablo?', primary='de', reported='it', speech=0.7, again=again)) == 'Che Dico Pablo?'


def test_a_slow_second_hearing_does_not_hold_the_question(ask):
    release = threading.Event()
    ask.chat.OWN_LANGUAGE_HEARING_WAIT_SECONDS = 0.05
    ask.chat._hear_in_own_language = lambda *_: release.wait(5)
    try:
        assert asked(ask('给我点意思。', primary='es', speech=0.7)) is None
    finally:
        release.set()
    assert ask.chat.record_fallback.call_args.kwargs['reason'] == 'timeout'


@pytest.mark.parametrize('primary, speech', [('en', 1.0), ('en-GB', 1.0), ('', 1.0), ('de', 0.2), ('de', 2.0)])
def test_the_clip_is_heard_once_when_a_second_hearing_cannot_help(ask, primary, speech):
    ask('What is on my calendar?', primary=primary, speech=speech, again='Was steht an?')
    ask.chat.modulate_prerecorded_from_bytes.assert_not_called()


@pytest.mark.parametrize('service', [('modulate', 'es', 'velma-2'), ('parakeet', 'es', 'parakeet')])
def test_no_other_recognizer_and_no_known_language_is_heard_twice(ask, service):
    ask('给我点意思。', primary='es', speech=0.7, service=service)
    ask.chat.modulate_prerecorded_from_bytes.assert_not_called()


def test_a_long_question_in_a_new_language_is_answered_as_asked(ask):
    question = '明日の会議は何時からですか'
    assert asked(ask(question, primary='de', speech=2.1)) == question
    assert asked(ask(question, primary='en', speech=0.7)) == question


def test_a_users_english_question_keeps_its_first_transcript(ask):
    assert asked(ask('What time is it?', primary='de', reported='en', speech=0.7, again='Was ist das?')) == (
        'What time is it?'
    )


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


def test_question_language_rules():
    assert question_languages('Che ore sono?', 'it') == {'it'}
    assert question_languages('nine danka.', 'zh-CN') == {'zh'}
    assert question_languages('どうぞ。', 'en') == {'ja'}  # the script outweighs the label
    for unknown in (('Yes.', 'en'), ('Yes.', 'multi'), ('Yes.', None), ('12', 'es')):
        assert question_languages(*unknown) == frozenset()
    assert in_other_script('どうぞ。') and not in_other_script('Omiで') and not in_other_script('...')
    assert is_only_sounds('Oh, hmm...') and not is_only_sounds('Oh no') and not is_only_sounds('3')


def test_a_text_must_fit_the_speech_that_holds_it():
    assert fits_speech('Che ore sono?', 0.67)
    assert fits_speech('Ja.', 0.0)
    assert fits_speech('今日の予定は', 0.6)
    assert not fits_speech('Das ist ein sehr guter Punkt.', 0.2)
    assert not fits_speech('ご視聴ありがとうございました', 0.2)
    assert not fits_speech('...', 1.0)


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

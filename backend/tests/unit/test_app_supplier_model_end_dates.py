"""An installed app keeps the model names compiled into it, so a name must leave the apps before it ends.

Scans the phone, Mac and Windows sources for supplier model names and fails when
one ends within 120 days. To fix a failure, move the app to the replacement on
the source page, or let the server name the model.
"""

import re
from datetime import date, timedelta
from pathlib import Path

from routers import desktop_realtime

ROOT = Path(__file__).resolve().parents[3]
NOTICE = timedelta(days=120)

SOURCES = {
    'app/lib': {'.dart'},
    'desktop/macos/Desktop/Sources': {'.swift'},
    'desktop/macos/agent/src': {'.ts'},
    'desktop/windows/src': {'.ts', '.tsx'},
}
# A quoted name, or one that ends a quoted URL. The names after each supplier's
# prefix keep event names such as "gemini-stream" out.
MODEL_NAME = re.compile(
    r'''(?:["'`]|model=)(?:models/)?'''
    r'''((?:gpt-|whisper-\d|gemini-(?:\d|live|embedding)|claude-(?:opus|sonnet|haiku)-|text-embedding-|nova-\d|eleven_)'''
    r'''[a-z0-9._-]*)["'`]'''
)

PREFIXES = ('gpt-', 'whisper-', 'gemini-', 'claude-', 'text-embedding-', 'nova-', 'eleven_')  # keeps the scan fast

OPENAI = 'https://developers.openai.com/api/docs/deprecations'
GOOGLE = 'https://aistudio.google.com/docs/deprecations'
# Left out: gemini-2.5-flash and gemini-2.5-pro. They ended on 2026-12-01, and
# Google answers them with their replacements, so an installed app still works.
END_DATES = {
    'gemini-2.0-flash': (date(2026, 6, 1), GOOGLE),
    'gpt-4o-mini-tts': (date(2027, 1, 6), OPENAI),
    'gpt-4o-transcribe-diarize': (date(2027, 2, 26), OPENAI),
    'whisper-1': (date(2027, 2, 26), OPENAI),
    'gemini-2.5-flash-native-audio-preview-12-2025': (date(2027, 3, 31), GOOGLE),
    'gpt-realtime-2': (date(2027, 6, 1), OPENAI),
    'gemini-embedding-001': (date(2028, 5, 14), GOOGLE),
}

# (file, name) pairs that may stay, and why.
ALLOWED = {
    # Not sent: a saved name is read as its replacement.
    ('app/lib/models/custom_stt_config.dart', 'gemini-2.5-flash-native-audio-preview-12-2025'),
    # The phone's OpenAI options are moving in a change of their own. Delete these with it.
    ('app/lib/models/stt_provider.dart', 'gpt-4o-transcribe-diarize'),
    ('app/lib/models/stt_provider.dart', 'whisper-1'),
    ('app/lib/services/sockets/transcription_polling_service.dart', 'gpt-4o-transcribe-diarize'),
    ('app/lib/services/sockets/transcription_polling_service.dart', 'whisper-1'),
}


def _compiled_names() -> dict[str, set[str]]:
    """Every supplier model name in the apps, with the files that carry it."""
    names: dict[str, set[str]] = {}
    for root, suffixes in SOURCES.items():
        for path in (ROOT / root).rglob('*'):
            # Translations are most of the bytes and name no model.
            if path.suffix not in suffixes or '.test.' in path.name or 'l10n' in path.parts:
                continue
            text = path.read_text(encoding='utf-8')
            if not any(prefix in text for prefix in PREFIXES):
                continue
            for name in MODEL_NAME.findall(text):
                names.setdefault(name, set()).add(path.relative_to(ROOT).as_posix())
    return names


def _ending(names: dict[str, set[str]], today: date) -> list[str]:
    return [
        f'{name} ends {END_DATES[name][0]} ({END_DATES[name][1]}): {file}'
        for name, files in sorted(names.items())
        if name in END_DATES and END_DATES[name][0] <= today + NOTICE
        for file in sorted(files)
        if (file, name) not in ALLOWED
    ]


def test_no_app_carries_a_model_name_that_is_about_to_end():
    names = _compiled_names()
    # The scan still sees each app; a moved folder must not pass as "nothing found".
    for root in SOURCES:
        assert any(file.startswith(root) for files in names.values() for file in files), root
    assert not _ending(names, date.today()), f'compiled names: {sorted(names)}'


def test_the_server_names_no_voice_model_that_is_about_to_end():
    named = (desktop_realtime._OPENAI_REALTIME_MODEL, desktop_realtime._GEMINI_LIVE_MODEL)
    names = {name.removeprefix('models/'): {'backend/routers/desktop_realtime.py'} for name in named}
    assert not _ending(names, date.today())


def test_a_name_fails_from_120_days_before_its_end():
    names = {'gpt-realtime-2': {'desktop/windows/src/example.ts'}}
    assert not _ending(names, date(2027, 1, 31))
    assert _ending(names, date(2027, 2, 1))

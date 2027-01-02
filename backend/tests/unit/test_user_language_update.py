"""Primary language changes preserve single-language mode (#5465)."""

from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from routers import users


@pytest.fixture
def preference_store(monkeypatch: pytest.MonkeyPatch) -> Mock:
    store = Mock()
    monkeypatch.setattr(users, 'get_user_transcription_preferences', store.read)
    monkeypatch.setattr(users, 'set_user_language_preference', store.write_language)
    monkeypatch.setattr(users, 'set_user_transcription_preferences', store.write_mode)
    return store


@pytest.mark.parametrize('language', ['en', 'vi', 'es', 'mt', 'multi'])
@pytest.mark.parametrize('previous', [True, False, None])
def test_language_update_preserves_or_requires_single_language_mode(
    preference_store: Mock, language: str, previous: bool | None
) -> None:
    preference_store.read.return_value = {} if previous is None else {'single_language_mode': previous}
    # Maltese is accepted for transcription but lacks live multilingual support.
    # 'multi' explicitly selects auto-detection instead of a primary language.
    expected = language == 'mt' or (language != 'multi' and previous is True)

    result = users.set_user_language(users.SetUserLanguageRequest(language=language), uid='user')

    preference_store.write_language.assert_called_once_with('user', language)
    preference_store.write_mode.assert_called_once_with('user', single_language_mode=expected)
    assert result == {'status': 'ok', 'single_language_mode': expected}
    assert result['single_language_mode'] is expected


@pytest.mark.parametrize('language', ['my', 'am', 'lo'])
def test_unaccepted_language_leaves_preferences_untouched(preference_store: Mock, language: str) -> None:
    with pytest.raises(HTTPException) as exc:
        users.set_user_language(users.SetUserLanguageRequest(language=language), uid='user')

    assert exc.value.status_code == 400
    preference_store.write_language.assert_not_called()
    preference_store.write_mode.assert_not_called()

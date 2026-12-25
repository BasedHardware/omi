"""Task descriptions compare equal across case, whitespace and the screen marker."""

from database import action_items as action_items_db

# ---------------------------------------------------------------------------
# _normalize_description
# ---------------------------------------------------------------------------


def test_normalize_strips_whitespace_and_lowercases():
    assert action_items_db._normalize_description('  Foo Bar  ') == 'foo bar'


def test_normalize_strips_screen_prefix():
    assert action_items_db._normalize_description('[screen] Email John') == 'email john'


def test_normalize_strips_screen_suffix():
    assert action_items_db._normalize_description('Email John [screen]') == 'email john'


def test_normalize_handles_none_and_empty():
    assert action_items_db._normalize_description(None) == ''
    assert action_items_db._normalize_description('') == ''

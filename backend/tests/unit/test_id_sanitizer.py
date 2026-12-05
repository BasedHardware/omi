"""Unit tests for database.id_sanitizer.clean_id."""

import pytest

from database.id_sanitizer import clean_id


def test_clean_id_allows_dotdot_inside_value():
    # Firestore document ids are not filesystem paths: 'a..b' is a valid id.
    assert clean_id("a..b") == "a..b"


def test_clean_id_strips_whitespace():
    assert clean_id("  uid-1  ", "uid") == "uid-1"


def test_clean_id_rejects_non_string_empty_and_overlong():
    with pytest.raises(ValueError, match="must be a string"):
        clean_id(None)
    with pytest.raises(ValueError, match="cannot be empty"):
        clean_id("   ")
    with pytest.raises(ValueError, match="exceeds maximum"):
        clean_id("x" * 257)


def test_clean_id_rejects_path_separators_and_nul():
    with pytest.raises(ValueError, match="prohibited"):
        clean_id("a/b")
    with pytest.raises(ValueError, match="prohibited"):
        clean_id("a\\b")
    with pytest.raises(ValueError, match="prohibited"):
        clean_id("a\x00b")

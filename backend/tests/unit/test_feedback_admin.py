"""Hermetic unit tests for feedback admin router key verification."""

import pytest
from fastapi import Header, status


ADMIN_KEY = os.environ.get("ADMIN_KEY", "")


def test_verify_admin_key_valid():
    """Test admin key verification with valid key."""
    from backend.router import verify_admin_key
    response = verify_admin_key(x_admin_key="valid-key")
    assert response.status_code == status.HTTP_200_OK


def test_verify_admin_key_unset_403():
    """Test that unset ADMIN_KEY returns 403."""
    from backend.router import verify_admin_key
    response = verify_admin_key()
    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_verify_admin_key_invalid_header():
    """Test admin key verification with invalid header."""
    from fastapi import HTTPException
    # Test that Header(...) signature is enforced
    try:
        response = verify_admin_key(x_admin_key="wrong-key")
        assert response.status_code == status.HTTP_403_FORBIDDEN
    except HTTPException as e:
        assert e.status_code == status.HTTP_403_FORBIDDEN

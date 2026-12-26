import pytest
from unittest.mock import MagicMock, patch

from database.referrals import claim_referral_trial


def test_invalid_referred_uid():
    """Invalid (empty or non-string) referred_uid should fail."""
    result = claim_referral_trial("", "referrer123", is_new_user=False)
    assert result == (False, "invalid_referred_uid")


def test_invalid_referrer_uid():
    """Invalid (empty or non-string) referrer_uid should fail."""
    result = claim_referral_trial("referred123", "", is_new_user=False)
    assert result == (False, "invalid_referrer_uid")


def test_successful_claim():
    """Valid uids should proceed to transaction (mocked)."""
    with patch("database.referrals.get_customer_firestore_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.collection.return_value.document.return_value.get.return_value = {}
        mock_client.collection.return_value.document.return_value.set = MagicMock()
        mock_get_client.return_value = mock_client

        result = claim_referral_trial("user_123", "referrer_456", is_new_user=True)
        assert result[0] is True  # Should succeed (mocked)
        assert result[1] != "invalid_referred_uid"


def test_transaction_failure():
    """Transaction failure should be caught and return 'transaction_failed'."""
    with patch("database.referrals.get_customer_firestore_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.collection.return_value.document.return_value.get.side_effect = Exception("Firestore error")
        mock_get_client.return_value = mock_client

        result = claim_referral_trial("user_123", "referrer_456", is_new_user=False)
        # Should catch the exception and return transaction_failed
        assert result[1] == "transaction_failed"


def test_uid_stripping():
    """UIDs should be stripped before use."""
    with patch("database.referrals.get_customer_firestore_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.collection.return_value.document.return_value.get.return_value = {}
        mock_client.collection.return_value.document.return_value.set = MagicMock()
        mock_get_client.return_value = mock_client

        result = claim_referral_trial("  user_123  ", "  referrer_456  ", is_new_user=False)
        # UIDs should be stripped, so this should work
        assert result[0] is True

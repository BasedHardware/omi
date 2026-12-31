"""Unit tests for Daily Summary response validation resilience (#8264, #1551).

Verifies that:
1. GET /v1/dev/user/daily-summaries skips malformed/corrupt summary records
   without failing the whole page with an HTTP 500 ResponseValidationError.
2. GET /v1/dev/user/daily-summaries/{summary_id} safely handles corrupt documents
   by raising HTTP 503 instead of an uncaught HTTP 500.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, Request

import database.daily_summaries as daily_summaries_db
from dependencies import ApiKeyAuth
from models.daily_summary import DailySummaryResponse
from routers.developer import get_developer_daily_summaries, get_developer_daily_summary


def _read_auth():
    return ApiKeyAuth(
        uid="uid1",
        scopes=["conversations:read"],
        app_id="test-app",
        key_id="test-key",
    )


def _make_valid_summary(summary_id="sum-1"):
    return {
        "id": summary_id,
        "date": "2026-10-12",
        "created_at": datetime(2026, 10, 12, 10, 0, 0, tzinfo=timezone.utc),
        "headline": "Productive Day",
        "overview": "Completed roadmap items.",
        "day_emoji": "🎯",
        "memories_learned": [
            {
                "memory_id": "mem-101",
                "content": "Learned about database schema migrations",
                "category": "engineering",
            }
        ],
    }


def _make_corrupt_summary(summary_id="sum-corrupt"):
    # Missing required string fields in memories_learned -> causes ValidationError in DailySummaryResponse
    return {
        "id": summary_id,
        "date": "2026-10-12",
        "memories_learned": [{"invalid_structure": 123}],
    }


class TestDeveloperDailySummaryValidationResilience:
    @patch.object(daily_summaries_db, "get_daily_summaries")
    def test_get_developer_daily_summaries_skips_malformed_records(self, mock_get_summaries):
        mock_get_summaries.return_value = [
            _make_valid_summary("sum-1"),
            _make_corrupt_summary("sum-corrupt-1"),
            "non-dict-record",
            _make_valid_summary("sum-2"),
        ]

        result = get_developer_daily_summaries(
            limit=30,
            offset=0,
            auth=_read_auth(),
            request=Request({'type': 'http', 'headers': [], 'path': '/v1/dev/user/daily-summaries', 'method': 'GET'}),
        )

        assert "summaries" in result
        summaries = result["summaries"]
        assert len(summaries) == 2
        # Verifies valid objects validate cleanly as DailySummaryResponse
        assert isinstance(summaries[0], DailySummaryResponse)
        assert summaries[0].id == "sum-1"
        assert summaries[1].id == "sum-2"

    @patch.object(daily_summaries_db, "get_daily_summary")
    def test_get_developer_daily_summary_valid(self, mock_get_summary):
        mock_get_summary.return_value = _make_valid_summary("sum-1")

        result = get_developer_daily_summary(
            summary_id="sum-1",
            auth=_read_auth(),
            request=MagicMock(),
        )

        assert isinstance(result, DailySummaryResponse)
        assert result.id == "sum-1"

    @patch.object(daily_summaries_db, "get_daily_summary")
    def test_get_developer_daily_summary_corrupt_is_unavailable(self, mock_get_summary):
        mock_get_summary.return_value = _make_corrupt_summary("sum-corrupt-1")

        with pytest.raises(HTTPException) as exc_info:
            get_developer_daily_summary(
                summary_id="sum-corrupt-1",
                auth=_read_auth(),
                request=MagicMock(),
            )

        assert exc_info.value.status_code == 503

    @patch.object(daily_summaries_db, "get_daily_summary")
    def test_get_developer_daily_summary_not_found_raises_404(self, mock_get_summary):
        mock_get_summary.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            get_developer_daily_summary(
                summary_id="sum-missing",
                auth=_read_auth(),
                request=MagicMock(),
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Daily summary not found"

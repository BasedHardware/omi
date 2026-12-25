"""Verify that pagination errors preserve the last complete release list."""

import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils import github_releases


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"message": "upstream error"}])
async def test_wrong_page_shape_preserves_last_good_release_list(payload):
    first_page = [{"tag_name": f"v1.0.{index}"} for index in range(100)]
    last_good = [{"tag_name": "v2.0.0"}]
    upstream = AsyncMock()
    upstream.get.side_effect = [
        MagicMock(status_code=200, **{"json.return_value": first_page}),
        MagicMock(status_code=200, **{"json.return_value": payload}),
    ]

    with (
        patch.object(github_releases, "get_generic_cache", side_effect=[None, last_good]),
        patch.object(github_releases, "set_generic_cache") as cache,
        patch.object(github_releases, "get_web_fetch_client", return_value=upstream),
    ):
        result = await github_releases.get_omi_github_releases("releases", tag_filter=re.compile(r"^v"))

    assert result == last_good
    cache.assert_called_once_with("releases", last_good, ttl=60)

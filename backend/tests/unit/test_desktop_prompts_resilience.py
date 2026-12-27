import pytest
from fastapi import HTTPException
from unittest.mock import MagicMock, patch

from routers.desktop_prompts import (
    get_desktop_prompts,
    prompt_matches_audience,
    spec_from_doc,
)


def _base_doc(**overrides):
    base = {
        'id': 'prompt-resilience-1',
        'type': 'stars',
        'question': 'How resilient is desktop prompts?',
        'active': True,
        'trigger': {'kind': 'app_launch', 'count': 1},
        'audience': {'rollout_pct': 100, 'min_build': 12000},
    }
    base.update(overrides)
    return base


class MockSnapshot:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


def test_min_build_string_fractional_and_invalid():
    # String representation of an integer is properly coerced
    doc_str = _base_doc(audience={'min_build': '12500'})
    assert prompt_matches_audience(doc_str, 'user-1', 'stable', 12600) is True
    assert prompt_matches_audience(doc_str, 'user-1', 'stable', 12400) is False

    # Fractional min_build keeps its fraction (matching Go adminopstail/prompts.go)
    doc_frac = _base_doc(audience={'min_build': 12000.5})
    assert prompt_matches_audience(doc_frac, 'user-1', 'stable', 12000) is False
    assert prompt_matches_audience(doc_frac, 'user-1', 'stable', 12001) is True

    # Corrupt, boolean, or non-finite values skip the prompt instead of showing it
    for bad in ('corrupt_build', True, float('nan'), float('inf')):
        doc_corrupt = _base_doc(audience={'min_build': bad})
        assert prompt_matches_audience(doc_corrupt, 'user-1', 'stable', 100) is False


def test_audience_channels_and_rollout_pct_broken_skip_prompt():
    # Broken audience or channels skips the prompt instead of defaulting open
    assert prompt_matches_audience(_base_doc(audience='bad'), 'user-1', 'stable', 0) is False
    assert prompt_matches_audience(_base_doc(audience={'channels': 'beta'}), 'user-1', 'stable', 0) is False

    # String representation of rollout_pct is properly parsed
    doc_zero = _base_doc(audience={'rollout_pct': '0'})
    assert prompt_matches_audience(doc_zero, 'user-1', 'stable', 0) is False
    assert prompt_matches_audience(_base_doc(audience={'rollout_pct': 0}), 'user-1', 'stable', 0) is False
    assert prompt_matches_audience(_base_doc(audience={'rollout_pct': 100}), 'user-1', 'stable', 0) is True

    # Out-of-range, corrupt, boolean, or non-finite rollout_pct skips the prompt
    for bad in (-1, 101, '101', 'invalid', True, float('inf'), float('-inf')):
        doc_corrupt = _base_doc(audience={'rollout_pct': bad})
        assert prompt_matches_audience(doc_corrupt, 'user-1', 'stable', 0) is False


def test_spec_from_doc_non_iterable_options():
    # When options is an int or bool instead of list, it doesn't crash with TypeError
    doc_int_opts = _base_doc(options=12345)
    spec = spec_from_doc(doc_int_opts)
    assert spec is not None
    assert spec.options == []

    # When options is None, default empty list is preserved
    doc_none_opts = _base_doc(options=None)
    spec_none = spec_from_doc(doc_none_opts)
    assert spec_none is not None
    assert spec_none.options == []


def test_spec_from_doc_malformed_counts():
    # Malformed trigger count and max_per_day fallback gracefully
    doc_malformed = _base_doc(
        trigger={'count': float('inf')},
        max_per_day=float('-inf'),
        cta={'label': {'bad': 1}, 'url': ['https://example.com']},
    )
    spec = spec_from_doc(doc_malformed)
    assert spec is not None
    assert spec.trigger_count == 0
    assert spec.max_per_day == 1
    assert spec.cta_label is None
    assert spec.cta_url is None


def test_get_desktop_prompts_query_validation():
    # build < 0 raises HTTP 400
    with pytest.raises(HTTPException) as exc_info:
        get_desktop_prompts(build=-1, uid='user-1')
    assert exc_info.value.status_code == 400
    assert 'build must be non-negative' in exc_info.value.detail

    # channel empty or overly long raises HTTP 400
    with pytest.raises(HTTPException) as exc_info_channel:
        get_desktop_prompts(channel='', uid='user-1')
    assert exc_info_channel.value.status_code == 400

    with pytest.raises(HTTPException) as exc_info_long:
        get_desktop_prompts(channel='a' * 65, uid='user-1')
    assert exc_info_long.value.status_code == 400


def test_get_desktop_prompts_per_document_error_isolation():
    valid_doc = _base_doc(id='valid-1')
    malformed_snapshot = MagicMock()
    malformed_snapshot.id = 'poison-doc'
    malformed_snapshot.to_dict.side_effect = Exception('Firestore error for alice@example.com')

    valid_snapshot = MockSnapshot('valid-1', valid_doc)
    invalid_audience_snapshot = MockSnapshot(
        'invalid-aud-1',
        _base_doc(id='invalid-aud-1', audience={'rollout_pct': 101}),
    )

    with patch(
        'routers.desktop_prompts.list_active_desktop_prompt_snapshots',
        return_value=[malformed_snapshot, invalid_audience_snapshot, valid_snapshot],
    ), patch('routers.desktop_prompts.logger') as mock_logger:
        res = get_desktop_prompts(channel='stable', build=13000, uid='user-1')
        assert len(res.prompts) == 1
        assert res.prompts[0].id == 'valid-1'
        assert mock_logger.warning.call_count == 1
        assert 'exc_info' not in mock_logger.warning.call_args.kwargs
        assert 'alice@example.com' not in ' '.join(str(a) for a in mock_logger.warning.call_args.args)


def test_get_desktop_prompts_db_failure_shielded():
    with patch(
        'routers.desktop_prompts.list_active_desktop_prompt_snapshots',
        side_effect=RuntimeError('DB failed for alice@example.com'),
    ), patch('routers.desktop_prompts.logger') as mock_logger:
        with pytest.raises(HTTPException) as exc_info:
            get_desktop_prompts(uid='user-1')
        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == 'Failed to retrieve desktop prompts'
        assert mock_logger.error.call_count == 1
        assert 'exc_info' not in mock_logger.error.call_args.kwargs
        assert 'alice@example.com' not in ' '.join(str(a) for a in mock_logger.error.call_args.args)

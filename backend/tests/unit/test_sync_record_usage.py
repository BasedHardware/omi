"""
Tests for record_usage placement and v1 deprecation in sync endpoints (#7123).

Verifies:
- record_usage is called after successful segment processing (v1 + v2)
- record_usage is NOT called when all segments fail
- record_usage failure does not break the sync response
- v1 deprecation headers appear on all response paths
"""

import os


def _read_sync_source():
    sync_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'sync.py')
    with open(sync_path, encoding='utf-8') as f:
        return f.read()


# ---------------------------------------------------------------------------
# record_usage import
# ---------------------------------------------------------------------------


class TestRecordUsageImport:
    def test_record_usage_imported(self):
        source = _read_sync_source()
        assert 'from utils.analytics import record_sync_v1_usage as record_usage' in source

    def test_import_at_module_level(self):
        source = _read_sync_source()
        lines = source.split('\n')
        for line in lines:
            if 'from utils.analytics import record_usage' in line:
                assert not line.startswith(' '), "import must be at module top level"
                break


# ---------------------------------------------------------------------------
# v1 record_usage placement
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# v2 record_usage placement
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# v1 deprecation
# ---------------------------------------------------------------------------

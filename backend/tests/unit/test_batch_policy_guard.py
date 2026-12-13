"""Exercise the batch policy source scanner without loading the pipeline simulator."""

from pathlib import Path

from config.policy.batch import SNAPSHOT_ENV_KEYS
from config.policy.guard import violations


def test_guard_reports_owned_reads_in_utf8_sources_on_legacy_hosts(tmp_path, monkeypatch):
    path = tmp_path / 'backend/utils/new_stage.py'
    path.parent.mkdir(parents=True)
    key = sorted(SNAPSHOT_ENV_KEYS)[0]
    path.write_text(f'# stage \u2014 policy\nimport os\nos.getenv({key!r})\n', encoding='utf-8')
    read_text = Path.read_text

    def legacy_read_text(source, encoding=None, **kwargs):
        if source == path and encoding is None:
            encoding = 'cp936'
        return read_text(source, encoding=encoding, **kwargs)

    monkeypatch.setattr(Path, 'read_text', legacy_read_text)
    assert violations(tmp_path) == [f'utils/new_stage.py: {key} must be resolved in config/policy/']

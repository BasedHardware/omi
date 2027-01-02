"""Apply one legacy render limit after checking the whole migration snapshot."""

from types import SimpleNamespace

from utils.llms import memory


def _row(text):
    return SimpleNamespace(content=text, ledger_schema_version=None)


def test_legacy_budget_is_shared_across_buckets_and_preserves_order():
    baseline = [_row('baseline')]
    manual = [_row('manual')]
    generated = [_row(f'item-{i:04d} ' + 'x' * 600) for i in range(1001)]
    result = memory._render_legacy_prompt_context('user', baseline, manual, generated)
    lines = [line[2:] for line in result.splitlines() if line.startswith('- ')]
    assert len(lines) == 40
    assert 'baseline' in lines and 'manual' in lines
    assert [line for line in lines if line.startswith('item-')] == [row.content[:500] for row in generated[:38]]
    assert len(generated[0].content) > 500


def test_migration_sees_legacy_rows_beyond_render_budget(monkeypatch):
    ledger = [SimpleNamespace(ledger_schema_version=memory.LEDGER_SCHEMA_VERSION) for _ in range(45)]
    rows = ledger + [_row('still visible')]
    monkeypatch.setattr(memory, 'get_prompt_data', lambda uid: ('user', [], [], rows))
    monkeypatch.setattr(memory, '_render_ledger_prompt_context', lambda name, rows: f'profile {len(rows)}')
    monkeypatch.setattr(memory, 'read_ledger_migration_completion', lambda *a, **kw: object())
    _, result = memory.get_prompt_memories('user')
    assert 'profile 45' in result
    assert 'Migration compatibility context' in result
    assert 'still visible' in result

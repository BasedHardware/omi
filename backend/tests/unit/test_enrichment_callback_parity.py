"""Static tripwire: the enrichment callback and its frozen legacy copy stay identical.

C2 moved the ``sr-`` callback to ``utils/enrichment/callback.py``. ``utils/sync/pipeline.py`` is frozen
(#21932/#20662) and keeps its copy for the non-coalescing direct path, so a change to either body must be
mirrored until the legacy copy is deleted (C11). Log calls are excluded: the new copy logs no conversation id.
This compares source structure only; behaviour is covered by the callback tests that drive the legacy copy
and by the batch enrichment tests that drive this one.
"""

import ast
from pathlib import Path

import pytest

from utils.enrichment import callback

BACKEND = Path(__file__).resolve().parents[2]


def _function(path: str, name: str) -> ast.FunctionDef:
    tree = ast.parse((BACKEND / path).read_text())
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)


class _DropLogsAndDocstrings(ast.NodeTransformer):
    def visit_Expr(self, node: ast.Expr):
        value = node.value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return None
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name)
            and value.func.value.id == 'logger'
        ):
            return None
        return node


def _shape(node: ast.FunctionDef) -> str:
    body = ast.Module(body=[_DropLogsAndDocstrings().visit(statement) for statement in node.body], type_ignores=[])
    return ast.dump(ast.fix_missing_locations(body), include_attributes=False)


def test_callback_body_matches_the_legacy_copy():
    legacy = _function('utils/sync/pipeline.py', '_reprocess_conversation_after_update')
    moved = _function('utils/enrichment/callback.py', 'enrich_conversation')
    assert ast.dump(legacy.args) == ast.dump(moved.args)
    assert _shape(legacy) == _shape(moved)

    legacy = _function('utils/sync/pipeline.py', '_finalize_sync_update')
    moved = _function('utils/enrichment/callback.py', '_finalize_sync_update')
    assert ast.dump(legacy.args) == ast.dump(moved.args)
    assert _shape(legacy) == _shape(moved)


def test_callback_helpers_share_the_legacy_custody_primitive():
    def shared_imports(path):
        tree = ast.parse((BACKEND / path).read_text())
        return {
            alias.asname or alias.name: (node.module, alias.name)
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if node.module == 'utils.enrichment.admission'
        }

    expected = {
        'ConversationAbsorbed': ('utils.enrichment.admission', 'ConversationAbsorbed'),
        'SyncConversationPersistenceFenced': ('utils.enrichment.admission', 'SyncConversationPersistenceFenced'),
        '_require_current_conversation_persistence': ('utils.enrichment.admission', 'require_current_persistence'),
        'require_transcript_decoded': ('utils.enrichment.admission', 'require_transcript_decoded'),
        '_run_conversation_created_webhook': ('utils.enrichment.admission', 'run_created_webhook'),
    }
    assert shared_imports('utils/sync/pipeline.py') == expected
    assert shared_imports('utils/enrichment/callback.py') == expected


def test_lineage_retry_language_matches_the_legacy_sentinel():
    legacy = ast.parse((BACKEND / 'utils/sync/pipeline.py').read_text())
    values = [
        node.value.value
        for node in legacy.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == '_LINEAGE_RETRY_LANGUAGE' for target in node.targets)
    ]
    assert values == [callback._LINEAGE_RETRY_LANGUAGE]


@pytest.mark.parametrize('entry_name', ['inline', 'queued'])
async def test_ordinary_sync_scope_survives_executor_and_resets_on_retry(entry_name, monkeypatch):
    from database.firestore_document_probe import FIRESTORE_BILLED_READS_BY_CALLER, _record
    from database.firestore_workload import Workload, current_workload
    from utils.executors import db_executor, run_blocking
    from utils.sync import go_finalization, pipeline

    module, entry = (
        (pipeline, pipeline._reprocess_conversation_after_update)
        if entry_name == 'inline'
        else (callback, callback.enrich_conversation)
    )
    source = {
        'source': 'omi',
        'status': 'processing',
        'data_protection_level': 'standard',
        'sync_content_revision': 2,
    }
    seen = []

    def load(*_args, **_kwargs):
        assert current_workload() is Workload.OTHER
        return source, False, lambda row: row

    def process(*_args):
        seen.append(current_workload())
        _record(('users', 'u', 'conversations', 'c'), True, caller='tests:sync_workload')
        if len(seen) == 1:
            raise RuntimeError('retry')

    monkeypatch.setattr(go_finalization, 'hold_source', load)
    monkeypatch.setattr(module, '_finalize_sync_update', process)
    scoped = FIRESTORE_BILLED_READS_BY_CALLER.labels(
        'users/conversations', 'lookup', 'tests:sync_workload', 'python', 'ordinary_sync'
    )
    before = scoped._value.get()
    with pytest.raises(RuntimeError, match='retry'):
        await run_blocking(db_executor, entry, 'u', 'c', 'en')
    await run_blocking(db_executor, entry, 'u', 'c', 'en')
    source['sync_merged_from'] = ['prior']
    await run_blocking(db_executor, entry, 'u', 'c', 'en')
    assert seen == [Workload.PYTHON_ORDINARY_SYNC, Workload.PYTHON_ORDINARY_SYNC, Workload.OTHER]
    assert scoped._value.get() == before + 2
    assert await run_blocking(db_executor, current_workload) is Workload.OTHER

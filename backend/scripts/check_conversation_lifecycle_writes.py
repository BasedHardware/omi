"""Static tripwire for the exclusive conversation lifecycle writer (#9687).

This is intentionally a static checker, not behavioral coverage. Its job is to
prevent a future router or processor from reviving a second lifecycle mutation
path after the service migration. Behavioral ordering remains covered by the
lifecycle contracts and finalization fuzzer.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOTS = ('backend/database', 'backend/routers', 'backend/services', 'backend/utils')
LIFECYCLE_SERVICE = 'backend/utils/conversations/lifecycle.py'
RAW_STORAGE_ALLOWLIST = {
    'backend/database/conversations.py',
    'backend/database/conversations_v3.py',
    'backend/database/conversation_status_transitions.py',
    'backend/database/conversation_finalization_jobs.py',
    # Atomic merge storage shares the finalization outbox; lifecycle.merge_jobs owns callers.
    'backend/database/conversation_merge_jobs.py',
    # Storage primitive for the 1 MiB-ceiling in_progress terminal; its only
    # caller is lifecycle.close_oversized_in_progress_conversation.
    'backend/database/oversized_conversation_terminal.py',
    # Snapshot-fenced close/restore storage; callable only via the lifecycle
    # methods guarded below, like the oversized terminal primitive above.
    'backend/database/stuck_backfill.py',
    # Reversible no-speech terminal: hidden completed shape with a prior-value
    # marker and an operator undo. No deletion, no content rewrite.
    'backend/database/no_speech_terminal.py',
}
LIFECYCLE_METHODS = {
    'upsert_conversation_with_lifecycle',
    'persist_processing_result_with_lifecycle',
    'create_conversation_if_absent_with_lifecycle',
    'transition_conversation_status',
    'claim_conversation_status',
    'set_conversation_as_discarded',
    'restore_conversation_from_discarded',
    'close_noise',
    'restore_noise',
    'close_no_speech',
    'restore_no_speech',
}
GENERIC_LIFECYCLE_MUTATION_METHODS = {'update_conversation'}
FINALIZATION_ADMISSION_METHODS = {
    'create_or_get_finalization_intent',
    'resume_blocked_byok_job_for_live_session',
}
LIFECYCLE_FIELDS = {
    'status',
    'discarded',
    'deferred',
    'finalization_job_id',
    'finalization_revision',
    'finalization_status',
}
PILOT_RUN_TRANSACTION_WRITES = {
    ('backend/services/selfheal_pilot.py', 'acquire_scan', 'state_ref'),
    ('backend/services/selfheal_pilot.py', 'write_prepared_cohort', 'state_ref'),
    ('backend/services/selfheal_pilot.py', 'try_reserve_admission', 'state_ref'),
    ('backend/services/selfheal_pilot.py', 'refuse_candidate', 'state_ref'),
    ('backend/services/selfheal_pilot.py', 'settle_admission_refusal', 'state_ref'),
    ('backend/services/selfheal_pilot.py', 'record_result', 'state_ref'),
    ('backend/services/selfheal_pilot.py', 'write_prepared_cohort', 'row_ref'),
    ('backend/services/selfheal_pilot.py', 'confirm_admission', 'row_ref'),
    ('backend/services/selfheal_pilot.py', 'try_reserve_admission', 'row_ref'),
    ('backend/services/selfheal_pilot.py', 'refuse_candidate', 'row_ref'),
    ('backend/services/selfheal_pilot.py', 'settle_admission_refusal', 'row_ref'),
    ('backend/services/selfheal_pilot.py', 'record_result', 'row_ref'),
}


def _dict_keys(node: ast.AST) -> set[str]:
    if not isinstance(node, ast.Dict):
        return set()
    keys: set[str] = set()
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            keys.add(key.value)
    return keys


def _is_hidden_noise_close(relative_path: str, payload: ast.Dict) -> bool:
    """The approved operator close cannot publish a visible row.

    Its restore is revision-fenced and returns the saved in-progress state.
    Require all atomic hide markers; a bare completed write still fails.
    """
    if relative_path not in {
        'backend/database/stuck_backfill.py',
        'backend/database/no_speech_terminal.py',
    }:
        return False
    fields = {
        key.value if isinstance(key, ast.Constant) else key.id if isinstance(key, ast.Name) else None: value
        for key, value in zip(payload.keys, payload.values)
    }
    return isinstance(fields.get('MARKER'), ast.Dict) and all(
        isinstance(fields.get(key), ast.Constant) and fields[key].value is True
        for key in ('discarded', 'TERMINAL_NO_DERIVED_EFFECTS_FIELD')
    )


def _is_sync_donor_tombstone_discard(relative_path: str, node: ast.Call) -> bool:
    """Assignment may stamp discarded=True only as part of a redirect tombstone.

    User discard stays owned by the lifecycle service. A donor write that also
    sets deleted + sync_merged_into is the indexed hide for merge redirects,
    not a second discard authority.
    """
    if relative_path != 'backend/utils/sync/assignment.py':
        return False
    payloads = [_dict_keys(argument) for argument in node.args]
    payloads.extend(_dict_keys(keyword.value) for keyword in node.keywords)
    return any({'deleted', 'discarded', 'sync_merged_into'} <= keys for keys in payloads)


def _literal_lifecycle_fields(node: ast.AST) -> set[str]:
    if not isinstance(node, ast.Dict):
        return set()
    fields: set[str] = set()
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value in LIFECYCLE_FIELDS:
            fields.add(key.value)
    return fields


def _is_conversation_reference_expression(node: ast.AST) -> bool:
    """Recognize Firestore conversation refs without trusting local names."""
    for descendant in ast.walk(node):
        if isinstance(descendant, ast.Constant) and descendant.value == 'conversations':
            return True
        if isinstance(descendant, ast.Name) and descendant.id == 'conversations_collection':
            return True
    return False


class _LifecycleWriteVisitor(ast.NodeVisitor):
    def __init__(self, relative_path: str) -> None:
        self.relative_path = relative_path
        self.errors: list[str] = []
        self.conversation_refs: set[str] = set()
        self.function_stack: list[str] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802 - AST visitor name
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # noqa: N802 - AST visitor name
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_Assign(self, node: ast.Assign) -> None:  # noqa: N802 - AST visitor name
        if _is_conversation_reference_expression(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.conversation_refs.add(target.id)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802 - AST visitor name
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr in LIFECYCLE_METHODS:
            restore_owner = (
                self.relative_path == 'backend/utils/conversations/no_speech_restore.py'
                and function.attr == 'restore_no_speech'
            )
            if self.relative_path != LIFECYCLE_SERVICE and not restore_owner:
                self.errors.append(
                    f'{self.relative_path}:{node.lineno}: direct lifecycle database call {function.attr}; '
                    f'use utils.conversations.lifecycle instead'
                )

        if isinstance(function, ast.Attribute) and function.attr in FINALIZATION_ADMISSION_METHODS:
            if self.relative_path != LIFECYCLE_SERVICE:
                self.errors.append(
                    f'{self.relative_path}:{node.lineno}: direct finalization admission {function.attr}; '
                    f'use utils.conversations.lifecycle instead'
                )

        if isinstance(function, ast.Attribute) and function.attr in GENERIC_LIFECYCLE_MUTATION_METHODS:
            fields = set()
            for argument in node.args:
                fields.update(_literal_lifecycle_fields(argument))
            for keyword in node.keywords:
                fields.update(_literal_lifecycle_fields(keyword.value))
            if fields:
                self.errors.append(
                    f'{self.relative_path}:{node.lineno}: generic conversation lifecycle write {sorted(fields)}; '
                    f'use utils.conversations.lifecycle instead'
                )

        if isinstance(function, ast.Attribute) and function.attr in {'update', 'set'}:
            fields = set()
            for argument in node.args:
                fields.update(_literal_lifecycle_fields(argument))
            for keyword in node.keywords:
                fields.update(_literal_lifecycle_fields(keyword.value))
            receiver_name = function.value.id if isinstance(function.value, ast.Name) else None
            first_argument_name = node.args[0].id if node.args and isinstance(node.args[0], ast.Name) else None
            is_transaction_write = receiver_name in {'transaction', 'txn'} and not self.relative_path.startswith(
                'backend/database/'
            )
            writes_conversation_ref = (
                receiver_name in self.conversation_refs or first_argument_name in self.conversation_refs
            )
            pilot_run_transaction_write = (
                len(self.function_stack) >= 2
                and (
                    self.relative_path,
                    self.function_stack[0],
                    first_argument_name,
                )
                in PILOT_RUN_TRANSACTION_WRITES
            )
            # Storage allowlisting must not bypass the completed-row contract.
            # Only the explicitly named finalization job reference is a job-only
            # completion; an unknown/renamed ref fails closed for review.
            job_only = (
                self.relative_path == 'backend/database/conversation_finalization_jobs.py'
                and first_argument_name == 'job_ref'
            )
            if self.relative_path in RAW_STORAGE_ALLOWLIST and not job_only:
                for payload in [*node.args, *(kw.value for kw in node.keywords)]:
                    if not isinstance(payload, ast.Dict):
                        continue
                    completed = any(
                        isinstance(key, ast.Constant)
                        and key.value == 'status'
                        and (
                            (isinstance(value, ast.Constant) and value.value == 'completed')
                            or (isinstance(value, ast.Attribute) and value.attr == 'completed')
                        )
                        for key, value in zip(payload.keys, payload.values)
                    )
                    if (
                        completed
                        and 'relevance_decision' not in _dict_keys(payload)
                        and not _is_hidden_noise_close(self.relative_path, payload)
                    ):
                        self.errors.append(
                            f'{self.relative_path}:{node.lineno}: completed conversation write requires relevance_decision'
                        )
            # A transaction-level lifecycle write outside the storage primitive
            # is a second authority even when the pasted-back ref is named
            # simply ``ref``. Direct document writes are flagged when their
            # Firestore construction structurally targets conversations.
            if (
                fields
                and self.relative_path not in RAW_STORAGE_ALLOWLIST
                and ((is_transaction_write and not pilot_run_transaction_write) or writes_conversation_ref)
                and not _is_sync_donor_tombstone_discard(self.relative_path, node)
            ):
                self.errors.append(
                    f'{self.relative_path}:{node.lineno}: raw lifecycle fields {sorted(fields)}; '
                    f'only the lifecycle service may own the transition'
                )
        self.generic_visit(node)


def _transcript_writer_violations(tree: ast.Module, relative_path: str) -> list[str]:
    """Static owner inventory for #15247; behavioral tests prove receipt precedence."""
    if relative_path != 'backend/database/conversations.py':
        return []
    policies = {
        'upsert_conversation_with_lifecycle': '_reapply_current_manual_assignments',
        'persist_processing_result_with_lifecycle': '_reapply_current_manual_assignments',
        # Apply the snapshot's receipt before encoding so the normal offload path still runs once.
        '_update_conversation_once': 'apply_manual_assignments',
        'update_conversation_segments': 'apply_manual_assignments',
        # Revision-fenced final-pass replacement remaps and reapplies current receipts.
        'promote_final_pass_if_current': 'apply_manual_assignments',
        'assign_conversation_speaker': 'manual_assignment',
        # These rewrite current transactional content rather than caller snapshots.
        'update_conversation_segment_text': 'prepare_conversation_for_read',
        'migrate_conversations_level_batch': 'decode_manual_speaker_assignments',
        'create_conversation_if_absent_with_lifecycle': None,
        # Field-scoped display-only translation merge: reads the transaction
        # snapshot inside _write and preserves raw text/projections (#15247).
        'materialize_translation': None,
        'materialize_translations': None,
    }
    errors = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
        writes = any(
            isinstance(n.func, ast.Attribute)
            and n.func.attr in {'set', 'update', 'create'}
            and isinstance(n.func.value, ast.Name)
            and n.func.value.id in {'transaction', 'txn', 'batch', 'doc_ref', 'conversation_ref'}
            for n in calls
        )
        transcript = any(isinstance(n, ast.Constant) and n.value == 'transcript_segments' for n in ast.walk(node))
        snapshot_input = any(a.arg == 'conversation_data' for a in node.args.args)
        if not writes or not (transcript or snapshot_input):
            continue
        required = policies.get(node.name)
        if node.name not in policies or (
            required and not any(isinstance(n.func, ast.Name) and n.func.id == required for n in calls)
        ):
            errors.append(f'{relative_path}:{node.lineno}: transcript writer {node.name} lacks current receipt policy')
    return errors


def _smart_merge_tombstone_violations(tree: ast.Module, relative_path: str) -> list[str]:
    """Pin the variable-payload lifecycle write to its reviewed storage owner.

    The generic literal-field scan cannot see ``donor_update``. If this call is
    renamed or moved, review the new writer before changing this inventory.
    """
    if relative_path != 'backend/database/smart_merge.py':
        return []
    owners = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'absorb_conversation']
    if len(owners) != 1:
        return [f'{relative_path}: smart-merge tombstone writer absorb_conversation is missing']
    calls = [
        node
        for node in ast.walk(owners[0])
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'update'
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == 'transaction'
        and len(node.args) == 2
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == 'donor_ref'
        and isinstance(node.args[1], ast.Name)
        and node.args[1].id == 'donor_update'
    ]
    if len(calls) != 1:
        return [f'{relative_path}: smart-merge tombstone writer must update donor_ref with donor_update exactly once']
    return []


def violations(source: str, relative_path: str) -> list[str]:
    tree = ast.parse(source, filename=relative_path)
    visitor = _LifecycleWriteVisitor(relative_path)
    visitor.visit(tree)
    return (
        visitor.errors
        + _transcript_writer_violations(tree, relative_path)
        + _smart_merge_tombstone_violations(tree, relative_path)
    )


def _source_files() -> list[Path]:
    files: list[Path] = []
    for root in SOURCE_ROOTS:
        files.extend((REPO_ROOT / root).rglob('*.py'))
    return sorted(path for path in files if '__pycache__' not in path.parts)


def main() -> int:
    errors: list[str] = []
    for path in _source_files():
        relative = path.relative_to(REPO_ROOT).as_posix()
        errors.extend(violations(path.read_text(encoding='utf-8'), relative))
    if errors:
        print('Conversation lifecycle write guard failed:', file=sys.stderr)
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print('Conversation lifecycle write guard passed.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Discover migrated boolean declarations and derive their fail field from the parser.

Only the missing-value policy is encoded by ``fail``. During this migration,
shadow/off retain the original token grammar and serve uses refactor_modes.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re
import sys


def parser_defaults(root: Path) -> dict[str, str]:
    if not (root / 'backend/config/refactor_modes.py').is_file():
        return {}
    sys.path.insert(0, str(root / 'backend'))
    from config.refactor_modes import default_off, default_on

    failures = {
        'on': 'open' if default_on('__registry_default__', environ={}) else 'closed',
        'off': 'open' if default_off('__registry_default__', environ={}) else 'closed',
    }
    declarations: dict[str, str] = {}
    for path in sorted((root / 'backend/config').rglob('*.py')):
        tree = ast.parse(path.read_text())
        constants = {}
        aliases = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        constants[target.id] = node.value.value
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in (
                'config.refactor_switches',
                'config.refactor_modes',
            ):
                for imported in node.names:
                    if imported.name in ('default_on', 'default_off'):
                        aliases[imported.asname or imported.name] = imported.name.removeprefix('default_')
        boolean_calls = {'boolean': (1, 2)}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                parameters = [argument.arg for argument in node.args.args]
                for call in ast.walk(node):
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id == 'boolean'
                        and len(call.args) > 2
                        and all(isinstance(argument, ast.Name) for argument in call.args[1:3])
                    ):
                        key, default = (argument.id for argument in call.args[1:3])
                        if key in parameters and default in parameters:
                            boolean_calls[node.name] = (parameters.index(key), parameters.index(default))
        # A few legacy modules retain a local wrapper; resolve its callers too.
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                kinds = {
                    aliases[c.func.id]
                    for c in ast.walk(node)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in aliases
                }
                if len(kinds) == 1:
                    aliases[node.name] = next(iter(kinds))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or not node.args:
                continue
            kind = aliases.get(node.func.id)
            if node.func.id in boolean_calls:
                key_position, default_position = boolean_calls[node.func.id]
                kind = (
                    'on'
                    if len(node.args) > default_position
                    and isinstance(node.args[default_position], ast.Constant)
                    and node.args[default_position].value == 'true'
                    else 'off'
                )
                argument = node.args[key_position] if len(node.args) > key_position else None
            else:
                argument = node.args[0]
            key = (
                argument.value
                if isinstance(argument, ast.Constant)
                else constants.get(argument.id) if isinstance(argument, ast.Name) else None
            )
            if kind and isinstance(key, str) and key.isupper():
                fail = failures[kind]
                if key in declarations and declarations[key] != fail:
                    raise ValueError(f'conflicting boolean parser defaults for {key}')
                declarations[key] = fail
        if path.name == 'kill_switches.py':
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == 'KILL_SWITCHES' for t in node.targets
                ):
                    for key, value in ast.literal_eval(node.value).items():
                        declarations[key] = failures['on' if value else 'off']
    return declarations


OFF_WORDS = frozenset({"false", "0", "no", "off"})
OFF_WORD_COMPARE = re.compile(r"""(?:==|!=|\bin)\s*(?:frozenset|set)?[\s({\[]*["'](?:false|0|no|off)["']""", re.I)

# Kill switches whose reader still ignores some off words, so `X=0` or `X=off` can deploy cleanly and leave
# the feature on. This list may only shrink: read the switch with config.refactor_modes.default_on, then
# delete its line. Check the live value first, because an off word ignored today takes effect.
# Some document the single word as their contract or pin it in a test
# (BATCH_SCAN_PARKING, BATCH_VENDOR_ROUTING_ENABLED, the STT_PRERECORDED_* guards): ask the owner first.
PARTIAL_OFF_WORD_BASELINE = frozenset({
    "ACCOUNT_DELETION_GRACE_ENABLED",
    "AUDIO_DURABLE_OUTBOX_ENABLED",
    "BATCH_PIPELINE_BACKLOG_RELEASE_PAUSE_ON_FRESH",
    "BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED",
    "BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED",
    "BATCH_POLICY_KILL_SWITCH_LOG_ON_CHANGE_ENABLED",
    "BATCH_SCAN_PARKING",
    "BATCH_VENDOR_ROUTING_ENABLED",
    "BATCH_WORKER_SPLIT_LOGGING_ENABLED",
    "CLIENT_SUMMARIES_AT_CAP_ENABLED",
    "CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED",
    "CONVERSATIONS_LIST_LOCK_HEAL",
    "CONVERSATIONS_V3",
    "CONVERSATIONS_V3_BATCH_COMMIT_READS",
    "CONVERSATIONS_V3_PASS_BUDGET",
    "CONVERSATIONS_V3_RECONCILE_RETRY_RESPONSE",
    "CONVERSATION_COUNT_COALESCE_ENABLED",
    "CONVERSATION_SPEAKER_RESOLUTION_ENABLED",
    "DAILY_RECAP_LEARNING_REFS_ENABLED",
    "DESKTOP_LOOP_WATCHDOG_ENABLED",
    "ENRICHMENT_AGE_GATE_UNPARK_ENABLED",
    "ENRICHMENT_BACKFILL_ROUTING_ENABLED",
    "EPISODE_COMPOSER_DEFAULT_CONTEXT_ENABLED",
    "FAIR_USE_THROTTLE_DECAY_ENABLED",
    "FIRESTORE_WRITE_PROBE_ENABLED",
    "FSR_KG_CITATION_INDEX",
    "FSR_SMART_MERGE_PARTITION",
    "LLM_CONVERSATION_CAP_ENABLED",
    "OMI_BYOK_ROUTE_TYPED_ERRORS",
    "OMI_CANONICAL_DEMAND_WINDOW_ENABLED",
    "OMI_DEV_ACTION_ITEMS_READ_DETAILS_ENABLED",
    "OMI_DEV_ACTION_ITEMS_SKIP_NOOP_WRITES_ENABLED",
    "OMI_DEV_MEMORY_ADAPTIVE_CATEGORY_SCAN_ENABLED",
    "OMI_DEV_MEMORY_DEEP_PAGING_ENABLED",
    "OMI_DEV_MEMORY_REUSE_READ_WINDOWS_ENABLED",
    "OMI_EXTERNAL_LIST_CACHE_ENABLED",
    "OMI_EXTERNAL_LIST_METRICS_ENABLED",
    "OMI_LOG_INFO_CAP_ENABLED",
    "OMI_MEMORY_INCREMENTAL_INDEX_WINDOWS_ENABLED",
    "OMI_STAGED_PROMOTE_LONG_TTL_ENABLED",
    "OMI_STAGED_TASK_PROMOTE_EMPTY_CACHE_ENABLED",
    "PARAKEET_WINDOW_FIRST_TEXT_CUT_ENABLED",
    "PRERECORDED_SONIOX_FAILOVER_ENABLED",
    "PRIVATE_SYNC_LISTED_MANIFEST_READ_ENABLED",
    "PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED",
    "PUSHER_ABANDON_EVICTED_TOKENS",
    "PUSHER_AUDIO_FILE_INCREMENTAL_ENABLED",
    "PUSHER_PROJECTION_DEBT_DURABLE_ENABLED",
    "PUSHER_PROJECTION_QUEUE_WAIT_BOUND_ENABLED",
    "RECORD_AUDIO_PARTIAL_ENABLED",
    "RECORD_BARRIER_INLINE_FINISH",
    "RECORD_INTAKE_AGE_PRIORITY_ENABLED",
    "RECORD_SEAL_REPAIR_FRESH_ENABLED",
    "RECORD_SEAL_REPAIR_JOBS",
    "STALE_IN_PROGRESS_RECOVERY_ENABLED",
    "STT_CAP_FINALIZE_FORWARD_ENABLED",
    "STT_PRERECORDED_LANGUAGE_GATE_SHADOW",
    "STT_PRERECORDED_LANGUAGE_GUARD_ENABLED",
    "STT_PRERECORDED_SHORT_LID_GUARD_ENABLED",
    "STT_PRERECORDED_VENDOR_FAIL_FAST",
    "SYNC_EARLY_CAPTURE_CLAMP_ENABLED",
    "SYNC_FRESH_CONVERSATION_TURN",
    "SYNC_OPUS_RAW_FRAME_WRITES",
})


def partial_off_word_reads(sources: dict[str, str], kill_switches: set[str]) -> dict[str, str]:
    """Kill switches compared in place against some off words but not all, with one location each.

    Sees `os.getenv(KEY, ...)...` or `env.get(KEY, ...)...` compared with literals in backend Python.
    It does not follow a value through a variable or a helper's name parameter, or read a named word set.
    """
    found: dict[str, str] = {}
    for relative, text in sorted(sources.items()):
        if "env" not in text or not OFF_WORD_COMPARE.search(text):
            continue
        tree = ast.parse(text, filename=relative)
        constants = {
            target.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare) or len(node.ops) != 1:
                continue
            if any(isinstance(n, ast.Name) and n.id not in {"set", "frozenset"} for n in ast.walk(node.comparators[0])):
                continue  # a named word set: its words are not visible here
            words = {
                item.value.lower()
                for item in ast.walk(node.comparators[0])
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            }
            if not words & OFF_WORDS or OFF_WORDS <= words:
                continue
            for call in ast.walk(node.left):
                if not (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"getenv", "get"}
                    and call.args
                ):
                    continue
                argument = call.args[0]
                key = constants.get(argument.id) if isinstance(argument, ast.Name) else getattr(argument, "value", None)
                if isinstance(key, str) and key in kill_switches:
                    found.setdefault(key, f"{relative}:{node.lineno}")
    return found

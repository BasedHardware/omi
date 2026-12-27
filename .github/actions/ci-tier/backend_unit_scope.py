#!/usr/bin/env python3
"""Decide whether the backend unit suite applies to this run.

The workflow starts for every pull request, but draft pull requests defer the heavy `Backend unit suite`
check until `ready_for_review`. Non-draft pull requests publish this check and can require it. On a non-draft
pull request that changes nothing the suite covers, the shards are skipped and the gate job reports success.

Pull requests use the unit workflow's push paths plus Flutter backend client paths. Merge groups
use backend and Flutter backend client paths. Both also check paths referenced by backend unit tests.
Other callers can use the workflow's pull-request paths or name a `--paths-preset` for a policy defined here.
Missing or unreadable changed files fail closed.

    backend_unit_scope.py --workflow .github/workflows/backend-unit-tests.yml --event pull_request \
        --repo OWNER/REPO --pr 123        # writes applies=true|false and reason=... to $GITHUB_OUTPUT
    backend_unit_scope.py --workflow .github/workflows/backend-unit-tests.yml --event merge_group \
        --changed-files-file /tmp/merge-group-paths
    backend_unit_scope.py --workflow .github/workflows/backend-emulator-proofs.yml --event merge_group \
        --paths-preset emulator-proofs --changed-files-file /tmp/merge-group-paths
"""

import argparse
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

FILE_LIMIT = 3000  # the pull-request files API stops here; at or past it the list is not trusted
FLUTTER_BACKEND_CLIENT_PATH = "app/lib/backend/**"

# The emulator proofs' path policy. It lives here, not in the workflow's
# `pull_request.paths` filter, because the required "Backend emulator proofs"
# check must report on every pull request (#27478, SCA-6392). Only the merge
# group reads this list: pull requests report the check without the proofs.
#
# One glob per line in GitHub path-filter syntax. Re-derive from
# run-emulator-proofs.sh when a proof is added.
EMULATOR_PROOF_PATHS = (
    "backend/utils/memory/**",
    "backend/database/**",
    "backend/models/memory_apply.py",
    "backend/models/daily_sweep_dispatch.py",
    "backend/utils/llm/memories.py",
    "backend/models/product_memory.py",
    "backend/scripts/*_emulator_test.py",
    "backend/tests/integration/test_record_custody_append_emulator.py",
    "backend/tests/unit/test_record_seal_nojob_emulator.py",
    "backend/testing/lifecycle_properties/**",
    "backend/testing/lifecycle_sim/**",
    "backend/scripts/run-emulator-proofs.sh",
    "backend/llm_gateway/**",
    "backend/tests/integration/test_llm_gateway_idempotency_firestore.py",
    "backend/tests/integration/test_summary_task_promotion_emulator.py",
    "backend/tests/integration/test_candidate_accept_expiry_emulator.py",
    "backend/tests/unit/test_enrichment_age_gate_unpark_emulator.py",
    "backend/scripts/unpark_enrichment_age_gate.py",
    "backend/testing/replay_harness/**",
    "backend/testing/hermetic_network.py",
    "backend/testing/store_fixtures.py",
    "backend/tests/integration/test_recording_session_transactions_emulator.py",
    "backend/tests/integration/test_replay_harness_firestore.py",
    "backend/tests/unit/test_replay_harness*.py",
    "backend/utils/conversations/**",
    "backend/services/conversation_finalization.py",
    "backend/routers/conversation_finalization.py",
    "backend/tests/integration/test_replay_harness_titling_firestore.py",
    "backend/utils/batch_pipeline/**",
    "backend/config/record_*.py",
    "backend/config/batch_pipeline*.py",
    "backend/config/audio_archive.py",
    "backend/config/policy/**",
    "backend/utils/executors.py",
    "backend/testing/pipeline_sim/clock.py",
    "backend/utils/other/storage.py",
    "backend/utils/other/local_storage.py",
    "backend/utils/other/raw_audio*.py",
    "backend/pylock.toml",
    "firebase.json",
    "firestore.rules",
    ".github/workflows/backend-emulator-proofs.yml",
    "backend/config/*.py",
    "backend/deploy/*.py",
    "backend/diarizer/*.py",
    "backend/models/*.py",
    "backend/omi_logging.py",
    "backend/routers/*.py",
    "backend/routers/listen/**",
    "backend/scripts/__init__.py",
    "backend/scripts/audit_conversation_purge_remainders.py",
    "backend/scripts/backend_import_graph.py",
    "backend/scripts/batch_pipeline_poll_state_census.py",
    "backend/scripts/check_cloud_run_env_drift.py",
    "backend/scripts/reconcile_batch_projection_ghost_holds.py",
    "backend/services/*.py",
    "backend/services/users/**",
    "backend/testing/batch_push_chain/**",
    "backend/testing/firestore_read_budget.py",
    "backend/testing/listen_pusher_stack/**",
    "backend/testing/outbox_sim.py",
    "backend/testing/parity_pack_v0/**",
    "backend/testing/pipeline_sim/**",
    "backend/tests/__init__.py",
    "backend/tests/conftest.py",
    "backend/tests/integration/test_batch_allowance_holds.py",
    "backend/tests/integration/test_batch_held_dead_letter_firestore.py",
    "backend/tests/integration/test_batch_pipeline_intake_firestore.py",
    "backend/tests/integration/test_batch_pipeline_live_firestore.py",
    "backend/tests/integration/test_batch_pipeline_projection_firestore.py",
    "backend/tests/integration/test_batch_pipeline_projection_followup_firestore.py",
    "backend/tests/integration/test_batch_pipeline_silence_sizing_firestore.py",
    "backend/tests/integration/test_batch_projection_ghost_holds_firestore.py",
    "backend/tests/integration/test_batch_projection_held_dead_letter_firestore.py",
    "backend/tests/integration/test_batch_push_wakes_whole_chain_firestore.py",
    "backend/tests/integration/test_conversation_batch_purge_emulator.py",
    "backend/tests/integration/test_conversation_purge_coalescing_emulator.py",
    "backend/tests/integration/test_conversation_purge_mixed_version_emulator.py",
    "backend/tests/integration/test_conversations_v3_finish_emulator.py",
    "backend/tests/integration/test_delayed_purge_emulator.py",
    "backend/tests/integration/test_firestore_read_budget_batch_unit.py",
    "backend/tests/integration/test_firestore_read_budget_conversation_page.py",
    "backend/tests/integration/test_firestore_read_budget_idle.py",
    "backend/tests/integration/test_firestore_read_budget_sync.py",
    "backend/tests/integration/test_go_handback_release_hold_firestore.py",
    "backend/tests/integration/test_go_transcript_parts_app_delete_firestore.py",
    "backend/tests/integration/test_held_custody_conformance.py",
    "backend/tests/integration/test_held_partial_cursor_emulator.py",
    "backend/tests/integration/test_parity_outbox_durability.py",
    "backend/tests/integration/test_repair_live_archive_firestore.py",
    "backend/tests/integration/test_partial_pull_conformance.py",
    "backend/tests/integration/test_pending_deletion_conformance.py",
    "backend/tests/integration/test_pipeline_ledger_firestore.py",
    "backend/tests/integration/test_pull_batch_parity.py",
    "backend/tests/integration/test_recovery_admission_conformance.py",
    "backend/tests/integration/test_recovery_custody_conformance.py",
    "backend/tests/integration/test_replay_harness_privacy_firestore.py",
    "backend/tests/integration/test_screen_sync_frame_queue_emulator.py",
    "backend/tests/integration/test_session_audio_purge_emulator.py",
    "backend/tests/integration/test_transcript_parts_owner_edits_firestore.py",
    "backend/tests/integration/test_store_conformance.py",
    "backend/tests/integration/test_summary_debt_repair_firestore.py",
    "backend/tests/integration/test_sync_reprocess_emulator.py",
    "backend/tests/support/__init__.py",
    "backend/tests/support/lifecycle_ast.py",
    "backend/tests/support/lifecycle_state_table.py",
    "backend/tests/support/lifecycle_writer_inventory.py",
    "backend/tests/support/pre_coalescing_worker.py",
    "backend/tests/unit/__init__.py",
    "backend/tests/unit/fixtures/__init__.py",
    "backend/tests/unit/fixtures/batch_shadow_metadata_query.py",
    "backend/tests/unit/fixtures/legacy_projection_release.py",
    "backend/tests/unit/fixtures/strict_firestore_transaction.py",
    "backend/tests/unit/test_batch_pipeline_artifacts.py",
    "backend/tests/unit/test_batch_pipeline_owner_chain_projection.py",
    "backend/tests/unit/test_batch_pipeline_projection_release.py",
    "backend/tests/unit/test_batch_pipeline_scheduler.py",
    "backend/tests/unit/test_candidate_accept_expiry.py",
    "backend/tests/unit/test_record_wal_handoff_emulator.py",
    "backend/utils/*.py",
    "backend/utils/account_cutover/**",
    "backend/utils/agent_capabilities/**",
    "backend/utils/capture/**",
    "backend/utils/enrichment/**",
    "backend/utils/home_feed/**",
    "backend/utils/llm/**",
    "backend/utils/llms/**",
    "backend/utils/mcp_server/**",
    "backend/utils/media/**",
    "backend/utils/messaging/**",
    "backend/utils/observability/**",
    "backend/utils/open_loops/**",
    "backend/utils/other/**",
    "backend/utils/retrieval/**",
    "backend/utils/rollout/**",
    "backend/utils/screen_frames/**",
    "backend/utils/speaker_tag_prompts/**",
    "backend/utils/speakers/**",
    "backend/utils/stt/**",
    "backend/utils/sync/**",
    "backend/utils/task_intelligence/**",
    "backend/utils/translation_core/**",
    "backend/utils/workers/**",
    ".github/actions/ci-tier/backend_unit_scope.py",
)
PATH_PRESETS = {"emulator-proofs": EMULATOR_PROOF_PATHS}


def workflow_paths(text, event):
    """Read a workflow trigger's paths by indentation, without a YAML library."""
    paths, state = [], None
    for line in text.splitlines():
        if re.fullmatch(rf"  {event}:\s*", line):
            state = "event"
        elif state and re.fullmatch(r"  \S.*", line):
            break  # the next trigger
        elif state == "event" and re.fullmatch(r"    paths:\s*", line):
            state = "paths"
        elif state == "paths":
            match = re.fullmatch(r"      - (['\"]?)(.+)\1\s*", line)
            if match:
                paths.append(match.group(2))
            elif line.strip() and not line.strip().startswith("#"):
                break
    return paths


def glob_regex(pattern):
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out), re.DOTALL)


def covers(patterns, files):
    regexes = [glob_regex(pattern) for pattern in patterns]
    return next((name for name in files if any(regex.fullmatch(name) for regex in regexes)), None)


def changed_files(repo, pr, runner=subprocess.run):
    done = runner(
        [
            "gh",
            "api",
            "--paginate",
            f"repos/{repo}/pulls/{pr}/files?per_page=100",
            "--jq",
            ".[] | .filename, (.previous_filename // empty)",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if done.returncode:
        raise RuntimeError(f"gh api exited {done.returncode}: {(done.stderr or '').strip()[:200]}")
    return [line for line in done.stdout.splitlines() if line]


def selected_test(files):
    """A backend unit test the selector picks for these paths, by the same rules that later build the shards."""
    if not any("/" in name and not name.startswith("backend/") for name in files):
        return None
    selector = runpy.run_path(str(Path(__file__).resolve().parents[3] / "backend/scripts/select_backend_unit_tests.py"))
    tests, _ = selector["tests_for_changed_paths"](files, selector["discover_all_tests"](), allow_full_suite=False)
    return min(tests, default=None)


def decide(
    event,
    workflow_text,
    repo,
    pr,
    runner=subprocess.run,
    merge_group_files=None,
    merge_group_filter="backend",
    path_patterns=None,
    pull_request_files=None,
):
    """(applies, reason). Anything unexpected applies."""
    if event == "merge_group":
        try:
            if path_patterns is not None:
                patterns = path_patterns
            else:
                patterns = (
                    workflow_paths(workflow_text, "pull_request")
                    if merge_group_filter == "pull_request"
                    else ["backend/**", FLUTTER_BACKEND_CLIENT_PATH]
                )
            if not patterns:
                return True, "no pull-request paths found in the workflow"
            if merge_group_files is None:
                return True, "merge-group changed paths are unavailable"
            files = merge_group_files
            hit = covers(patterns, files) if files else None
            if hit:
                return True, f"changes {hit!r}"
            if path_patterns is None and merge_group_filter == "backend" and (test := selected_test(files)):
                return True, f"selects backend unit test: {test}"
            if not files:
                return False, "merge group has no changed paths"
            return False, f"none of {len(files)} merge-group changed paths is covered by the suite"
        except Exception as error:  # noqa: BLE001 - run the suite rather than skip it on any doubt
            return True, f"scope lookup failed: {error}"
    if event != "pull_request":
        return True, f"{event or 'unknown'} event"
    try:
        patterns = path_patterns if path_patterns is not None else workflow_paths(workflow_text, "push")
        if not patterns:
            return True, "no paths found for the event"
        if path_patterns is None:
            patterns.append(FLUTTER_BACKEND_CLIENT_PATH)
        if pull_request_files is not None:
            files = pull_request_files
        else:
            if not repo or not str(pr).isdigit():
                return True, "pull request not identified"
            files = changed_files(repo, pr, runner)
        if not files:
            return True, "the pull request lists no changed files"
        if len(files) >= FILE_LIMIT:
            return True, f"{len(files)} changed paths, at the API limit"
        hit = covers(patterns, files)
        if hit:
            return True, f"changes {hit}"
        if path_patterns is None and (test := selected_test(files)):
            return True, f"selects backend unit test: {test}"
        return False, f"none of {len(files)} changed paths is covered by the suite"
    except Exception as error:  # noqa: BLE001 - run the suite rather than skip it on any doubt
        return True, f"scope lookup failed: {error}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--event", default=os.environ.get("EVENT_NAME", ""))
    parser.add_argument("--repo", default=os.environ.get("REPO", ""))
    parser.add_argument("--pr", default=os.environ.get("PR_NUMBER", ""))
    parser.add_argument("--changed-files-file", default=os.environ.get("CHANGED_FILES_FILE", ""))
    parser.add_argument("--paths-preset", choices=sorted(PATH_PRESETS), default=os.environ.get("PATHS_PRESET", ""))
    parser.add_argument("--merge-group-filter", choices=("backend", "pull_request"), default="backend")
    args = parser.parse_args(argv)
    try:
        with open(args.workflow, encoding="utf-8") as stream:
            text = stream.read()
    except OSError:
        text = ""
    changed = None
    if args.changed_files_file:
        try:
            with open(args.changed_files_file, "rb") as stream:
                changed = [os.fsdecode(path) for path in stream.read().split(b"\0") if path]
        except OSError:
            pass
    patterns = PATH_PRESETS[args.paths_preset] if args.paths_preset else None
    applies, reason = decide(
        args.event,
        text,
        args.repo,
        args.pr,
        merge_group_files=changed if args.event == "merge_group" else None,
        merge_group_filter=args.merge_group_filter,
        path_patterns=patterns,
        pull_request_files=changed if args.event == "pull_request" else None,
    )
    line = f"applies={'true' if applies else 'false'}\nreason={reason}\n"
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(line)
    print(f"Backend unit scope: applies={'true' if applies else 'false'} ({reason})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

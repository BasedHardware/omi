#!/usr/bin/env python3
"""Pick the Dart test files a pull request can affect.

Main pushes, manual runs, the schedule and the nightly call keep the whole
suite, so a miss here is found on main and never becomes release evidence.

A test is selected when it

* is itself changed;
* is within HOPS imports of a changed file (import, export, part, and every
  branch of a conditional import);
* names a changed file, or a directory above it, in a string. Tests also read
  Dart source, native projects and shared fixtures from disk;
* measures a budget over the whole app (ALWAYS).

Keep three hops: two missed production_shell_gate_test on dd3cd6ac2. Test
helpers have no limit within test/. For translations, start at consumers of
changed keys rather than the generated localization library.

--output writes app-relative paths (empty means full). --plan writes a
GitHub Actions matrix, expanding even a full fallback into explicit shards.
"""

import argparse
import heapq
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]

# Every test is compiled against these, or runs through them.
FULL_SUITE = re.compile(
    r"""
    app/(?:pubspec\.(?:yaml|lock)|build\.yaml|l10n\.yaml|flavorizr\.yaml|shorebird\.yaml|(?:.*/)?dart_test\.yaml)$
    | app/test\.sh$
    | app/packages/
    | app/test/(?:.*/)?flutter_test_config\.dart$
    | app/setup/prebuilt/
    | \.github/workflows/mobile-(?:app|pr)-checks\.yml$
    | \.github/actions/(?:detect-changes|restore-flutter-cache)/
    | \.github/scripts/(?:test_)?select_dart_tests\.py$
    """,
    re.VERBOSE,
)
DIRECTIVE = re.compile(r"^\s*(?:import|export|part)\s+(?!of\b)([^;]*);", re.MULTILINE)
QUOTED = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"")
INTERPOLATION = re.compile(r"\$\{[^}]*\}|\$\w+")
TEST_CONFIG = "flutter_test_config.dart"
HOPS = 3
ALWAYS = re.compile(r"app/test/perf/\w*budget_test\.dart$")


def strings(text):
    return [single or double for single, double in QUOTED.findall(text)]


def imports(path, text):
    """Repository paths a Dart file names in its directives, whether or not they exist."""
    found = set()
    for directive in DIRECTIVE.findall(text):
        for uri in strings(directive):
            if uri.startswith("package:omi/"):
                found.add("app/lib/" + uri.removeprefix("package:omi/"))
            elif ":" not in uri and uri.endswith(".dart"):
                found.add(posixpath.normpath(posixpath.join(posixpath.dirname(path), uri)))
    return found


class Graph:
    def __init__(self, root):
        self.text = {
            path.relative_to(root).as_posix(): path.read_text(encoding="utf-8", errors="replace")
            for tree in ("lib", "test", "integration_test", "tool")
            for path in sorted((root / "app" / tree).rglob("*.dart"))
        }
        self.tests = {path for path in self.text if path.startswith("app/test/") and path.endswith("_test.dart")}
        self.importers = {}
        for path, text in self.text.items():
            for target in imports(path, text):
                self.importers.setdefault(target, set()).add(path)
        # flutter test wraps every suite below a flutter_test_config.dart in it.
        for path in self.text:
            if posixpath.basename(path) == TEST_CONFIG:
                below = {test for test in self.tests if test.startswith(posixpath.dirname(path) + "/")}
                self.importers.setdefault(path, set()).update(below)
        self.named = {
            path: names for path, text in self.text.items() if path.startswith("app/test/") and (names := fragments(text))
        }

    def near(self, sources, *, test_only=False):
        """Bound library cycles, but follow shared test helpers to the end."""
        seen = edge = set(sources)
        depth = 0
        while edge and (test_only or depth < HOPS):
            edge = {
                importer
                for path in edge
                for importer in self.importers.get(path, ())
                if not test_only or importer.startswith("app/test/")
            } - seen
            seen |= edge
            depth += 1
        return seen & self.tests

    def readers(self, changed):
        """Files under app/test that name the changed path or a directory above it."""
        parts = changed.split("/")
        tails = {"/".join(parts[index:]) for index in range(len(parts))}
        above = {"/".join(parts[:end]) for end in range(2, len(parts))}
        if parts[0] == "app":
            above |= {"/".join(parts[1:end]) for end in range(2, len(parts))}
        return {
            path
            for path, (whole, starts) in self.named.items()
            if not whole.isdisjoint(tails | above) or any(tail.startswith(start) for start in starts for tail in tails)
        }


def fragments(text):
    """(strings that may be a path, starts of paths finished by interpolation)."""
    # A bare word such as 'test' or 'ios' is a path only where a directory is opened.
    whole, starts = set(re.findall(r"""Directory\(\s*['"](\w+)['"]""", text)), set()
    for value in strings(text):
        *interpolated, last = INTERPOLATION.split(value)
        for piece in interpolated:
            if "/" in piece.lstrip("./"):
                starts.add(piece.lstrip("./"))
        for piece in (*interpolated, last):
            if "/" in piece or "." in piece:
                whole.add(piece.strip("./"))
    return whole - {""}, starts


def changed_keys(root, base, paths):
    """Compare with the same merge base as scripts/changed-files, including deletions."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True, stderr=subprocess.PIPE)

    merge_base = git("merge-base", base, "HEAD").strip()
    tracked = set(git("ls-tree", "-r", "--name-only", merge_base, "--", "app/lib/l10n/").splitlines())
    keys = set()
    for path in paths:
        before = json.loads(git("show", f"{merge_base}:{path}")) if path in tracked else {}
        after = json.loads((root / path).read_text(encoding="utf-8")) if (root / path).exists() else {}
        if not isinstance(before, dict) or not isinstance(after, dict):
            raise ValueError("expected ARB object")
        # New keys have no existing callers. New call sites are themselves in the diff.
        keys.update(key.lstrip("@") for key in before if before[key] != after.get(key))
    return keys - {""}


def select(changed, root=ROOT, base="origin/main"):
    """(selected test paths, reason). No paths means the whole suite."""
    if not changed:
        return [], "no changed-file list"
    for path in changed:
        if FULL_SUITE.match(path):
            return [], f"{path} can affect every test"
        if path.startswith('"'):
            return [], f"unreadable path {path}"

    graph = Graph(root)
    sources, helpers, localization = set(), set(), []
    for path in changed:
        readers = graph.readers(path)
        if path.startswith("app/lib/l10n/"):
            localization.append(path)
            helpers |= readers
        elif path.startswith("app/test/") and not path.endswith("_test.dart"):
            helpers.update({path} | readers)
        else:
            sources.update({path} | readers)

    # Flutter resolves bundled font paths through this manifest. Follow both
    # direct loaders and shared render helpers, including re-exports.
    if any(path.startswith("app/assets/fonts/") for path in changed):
        helpers |= graph.readers("FontManifest.json")

    if localization:
        translations = [path for path in localization if path.endswith(".arb")]
        try:
            keys = changed_keys(root, base, translations) if translations else set()
        except (OSError, ValueError, subprocess.CalledProcessError):
            return [], "unreadable localization diff"
        if keys:
            for path, text in graph.text.items():
                if not path.startswith("app/lib/l10n/") and not keys.isdisjoint(re.findall(r"\w+", text)):
                    sources.add(path)
        helpers.update(test for test in graph.tests if "l10n" in test)
    near = graph.near(sources) | graph.near(helpers, test_only=True)
    tests = sorted(near | {test for test in graph.tests if ALWAYS.match(test)})
    return tests, f"{len(tests)} of {len(graph.tests)} test files for {len(changed)} changed paths"


# 2026-12-26: fit to 178 successful PR jobs. Setup is common to all runners.
# Shard 1 also runs WAL/analyze/TZ (144s) and the test.sh preamble (169s).
SETUP = 117
FIXED = 144 + 169
SCALE = 0.89
SLOTS = 4
THRESHOLD = 12 * 60
# Seconds of serialized loading and parallel execution from full-suite JSON
# reports. Keep outliers (>10s in either phase) and use the remaining means
# for the long tail and new files. Weights affect scheduling, never coverage.
DEFAULT_COST = (1.25, 1.46)
COST = {
    "app/test/harness/wal_index/wal_index_journal_integration_test.dart": (1.08, 30.00),
    "app/test/pages/conversations/home_phone_mic_test.dart": (1.57, 10.04),
    "app/test/pages/conversations/home_v3_test.dart": (1.50, 34.13),
    "app/test/pages/conversations/offline_sync_recording_blocks_test.dart": (2.94, 10.17),
    "app/test/pages/settings/connect_agent/integrations_agents_test.dart": (1.33, 11.10),
    "app/test/pages/settings/people_page_test.dart": (1.13, 10.49),
    "app/test/perf/foreground_budget_test.dart": (2.06, 10.54),
    "app/test/perf/locked_minute_budget_test.dart": (1.50, 64.86),
    "app/test/perf/production_shell_gate_test.dart": (3.73, 86.68),
    "app/test/perf/rage_click_semantics_cost_test.dart": (2.22, 12.48),
    "app/test/perf/scale_invariants_test.dart": (2.11, 36.20),
    "app/test/services/capture/capture_next_conversation_window_test.dart": (1.17, 12.09),
    "app/test/services/capture/capture_pendant_mute_test.dart": (1.61, 17.82),
    "app/test/services/capture/capture_transcript_coverage_test.dart": (1.39, 32.43),
    "app/test/services/pendant_journal/enrolled_recording_test.dart": (1.39, 16.88),
    "app/test/services/pendant_journal/sender_test.dart": (1.29, 13.31),
    "app/test/services/wals/cv1_wal_repair_test.dart": (1.13, 31.02),
    "app/test/services/wals/mobile_batch_vad_test.dart": (1.14, 18.85),
    "app/test/unit/bee_cloud_api_test.dart": (1.21, 13.34),
    "app/test/unit/custom_device_reconnect_listener_test.dart": (1.30, 40.11),
    "app/test/unit/firmware_mixin_mcumgr_retry_test.dart": (1.35, 28.70),
    "app/test/unit/intercom_signed_login_test.dart": (1.33, 16.01),
    "app/test/unit/legacy_framed_records_test.dart": (1.14, 35.13),
    "app/test/unit/legacy_storage_limitless_seam_test.dart": (1.21, 14.05),
    "app/test/unit/multi_file_storage_index_test.dart": (1.15, 483.95),
    "app/test/unit/remote_copy_store_test.dart": (18.36, 0.12),
    "app/test/unit/repeat_after_401_account_test.dart": (1.30, 10.79),
    "app/test/unit/ring_after_update_test.dart": (1.08, 183.27),
    "app/test/unit/ring_custody_download_test.dart": (1.32, 13.33),
    "app/test/unit/sdcard_interrupted_read_test.dart": (1.46, 64.39),
    "app/test/unit/sync_upload_batch_alloc_test.dart": (4.83, 10.87),
    "app/test/unit/wal_delta_index_test.dart": (1.17, 10.81),
    "app/test/unit/wal_index_chunk_hash_cache_test.dart": (1.30, 15.74),
    "app/test/unit/wal_index_journal_test.dart": (1.26, 14.62),
    "app/test/unit/wal_orphan_reclaim_test.dart": (1.17, 24.08),
    "app/test/unit/wal_orphan_recovery_test.dart": (1.39, 67.77),
    "app/test/unit/wal_orphan_short_pass_test.dart": (1.00, 19.23),
    "app/test/unit/wal_sqlite_store_test.dart": (1.26, 11.90),
    "app/test/unit/wal_working_set_test.dart": (1.08, 33.08),
    "app/test/visual_audit/visual_audit_large_text_test.dart": (1.81, 164.69),
    "app/test/visual_audit/visual_audit_light_rtl_test.dart": (2.77, 146.29),
    "app/test/visual_audit/visual_audit_mirror_test.dart": (1.03, 15.08),
    "app/test/visual_audit/visual_audit_smoke_test.dart": (1.68, 121.51),
    "app/test/widgets/apple_watch_connect_test.dart": (1.74, 26.50),
    "app/test/widgets/billing_currency_surfaces_test.dart": (1.34, 10.52),
    "app/test/widgets/cancel_check_my_omi_test.dart": (1.53, 10.07),
    "app/test/widgets/conversation_playback_sync_test.dart": (1.48, 18.18),
    "app/test/widgets/conversation_player_controls_test.dart": (1.27, 110.08),
    "app/test/widgets/home_locked_row_processing_test.dart": (2.12, 11.20),
    "app/test/widgets/money_actions_text_scale_test.dart": (2.13, 10.06),
    "app/test/widgets/omi_panes_test.dart": (1.63, 24.70),
    "app/test/widgets/onboarding_step_order_test.dart": (1.55, 10.62),
    "app/test/widgets/onboarding_trial_paywall_after_connect_test.dart": (1.54, 17.79),
    "app/test/widgets/play_billing_plans_sheet_test.dart": (1.30, 16.92),
    "app/test/widgets/pro_moment_actions_test.dart": (1.53, 34.20),
    "app/test/widgets/sync_completion_truth_test.dart": (1.30, 10.87),
    "app/test/widgets/trial_paywall_real_font_test.dart": (1.36, 15.05),
}


def estimate(tests):
    """Simulate Flutter -j 4: each slot must wait for the serial loader."""
    slots = [0.0] * SLOTS
    loaded = 0.0
    for test in sorted(tests):
        load, run = COST.get(test, DEFAULT_COST)
        loaded = max(loaded, heapq.heappop(slots)) + load
        heapq.heappush(slots, loaded + run)
    return SETUP + FIXED + SCALE * max(slots)


def partition(tests, seconds, sharding=True):
    """Deal long tests first, balancing load + one quarter of execution."""
    if not sharding or seconds <= THRESHOLD:
        return [sorted(tests)]
    loads = [FIXED / SCALE, 0, 0, 0]
    shards = [[] for _ in loads]

    def priority(test):
        load, run = COST.get(test, DEFAULT_COST)
        return (-(load + run / SLOTS + run), test)

    for position, test in enumerate(sorted(tests, key=priority), 1):
        # Reserve a test for the fixed lane even on a small, very slow selection.
        index = min(range(4), key=loads.__getitem__)
        if position == len(tests) and not shards[0]:
            index = 0
        load, run = COST.get(test, DEFAULT_COST)
        loads[index] += load + run / SLOTS
        shards[index].append(test)
    for shard in shards:
        shard.sort(key=lambda test: -COST.get(test, DEFAULT_COST)[1])
    return shards


def write_plan(output, tests):
    if not tests:
        tests = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "app/test").rglob("*_test.dart"))
    if not tests or any("\n" in test or "\r" in test for test in tests):
        raise ValueError("missing or unrepresentable Dart test inventory")
    seconds = estimate(tests)
    shards = partition(tests, seconds, os.environ.get("DART_PR_SHARDING", "").strip().lower() != "off")
    matrix = [
        {"id": i, "files": "\n".join(test.removeprefix("app/") for test in shard)}
        for i, shard in enumerate(shards, 1)
    ]
    with output.open("a", encoding="utf-8") as handle:
        print(f"shard_count={len(shards)}", file=handle)
        print(f"shards={json.dumps(matrix, separators=(',', ':'))}", file=handle)
    return f"predicted {seconds / 60:.1f} min on one runner, shard sizes {[len(s) for s in shards]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changed-files", type=Path, required=True)
    parser.add_argument("--base", default="origin/main")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--plan", type=Path)
    args = parser.parse_args()
    tests, reason = [], "DART_PR_SELECTION=off"
    if os.environ.get("DART_PR_SELECTION", "").strip().lower() != "off":
        try:
            changed = [line for line in args.changed_files.read_text(encoding="utf-8").splitlines() if line]
            tests, reason = select(changed, base=args.base)
        except Exception as error:  # A broken selector must widen the run, not end or narrow it.
            tests, reason = [], f"selection failed: {type(error).__name__}: {error}"
            print(f"::warning::Dart test {reason}")
    line = f"Dart tests: {'selected' if tests else 'whole suite'} ({reason})"
    if args.plan:
        line += ", " + write_plan(args.plan, tests)
    else:
        args.output.write_text("".join(test.removeprefix("app/") + "\n" for test in tests), encoding="utf-8")
    print(line)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

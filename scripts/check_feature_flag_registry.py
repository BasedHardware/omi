#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from feature_flag_parser_defaults import parser_defaults
from feature_flag_registry import (
    ADMISSION_BASELINE_PATH,
    LEVERS_ENV,
    REVIEW_GRACE_DAYS,
    RAMP_REQUIRED_FROM,
    ROOT,
    Read,
    SETTLED_DECISIONS,
    SETTLEMENT_PATH,
    SHADOW_EXPIRY_PATH,
    _ramp_applies_to,
    admission_baseline_errors,
    admission_errors,
    admission_snapshot,
    duplicate_declaration_sources,
    due_dates,
    effective_due,
    extract_action_declarations,
    extract_code_reads,
    extract_deploy_declarations,
    extract_file_reads,
    load_registry,
    parse_admission_baseline,
    ramp_due,
    relevant_code,
    render_admission_baseline,
    render_settlements,
    render_shadow_expiry,
    settlement_dates,
    shadow_expiry,
    source_text,
    validate_registry,
)

AS_OF = re.compile(r"<!-- feature-flag-registry as-of: (\d{4}-\d{2}-\d{2}) -->")

# Only new rollout rows are gated; existing rows still contribute to the count.
MAX_UNRAMPED_PER_OWNER = 2
ACCOUNT_OWNERS = {"dazheng"}
# Keys use owner_tokens(); exceptions require an ISO expires date and reason.
OWNER_BACKLOG_EXCEPTIONS: dict[str, dict[str, str]] = {
    # Only new keys need admission. SCA-2520 stays off pending serving and rollback reader proof.
    "goal: pipeline": {
        "expires": "2026-12-21",
        "reason": (
            "SCA-9157 Parakeet phrase-boosting switch and owner cohort (ramp due 2027-01-31), "
            "SCA-2520 default-off conversation writes and empty extension list (David T3 593dd317)"
        ),
        "keys": (
            "BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED,batch_parakeet_phrase_boost,"
            "CONVERSATION_HEADROOM_WRITES,CONVERSATION_BINARY_EXTENSIONS"
        ),
    },
    # Needed only while CR-1 #28956 adds its receipt-lookup switch; the Margin lead ramps or retires the
    # stale Goal: Margin rows separately.
    "goal: margin": {
        "expires": "2026-12-26",
        "reason": "David GO event:ev-2e80166a56f033ca6228 (CR-1 #28956)",
        "keys": "GO_BATCH_SESSION_RECEIPT_LOOKUP",
    },
}

REGISTRY_PATH = "config/feature-flags.yaml"
BASELINE_PATH = "config/feature-flag-registry-baseline.json"
RULINGS_PATH = "config/feature-flag-registry-rulings.json"
# Pipeline flag budget (backend/docs/adr/0009-flag-budget-review-dates-reported.md): owned exceptions carry a
# review_by date.
BUDGET_PATH = "backend/config/flag_budget.json"
# Keys that must never get a rule. The flag writers refuse the same list; do not copy it here.
REFUSED_RULES_PATH = "backend/config/refused_flag_rules.py"
RULE_SOURCES = ("config", "scripts", "backend/scripts", "backend/deploy", "backend/charts", ".github/workflows", ".github/actions")
# Allow the reviewed seed once, when the merge-base predates the baseline file.
BASELINE_SEED_SHA256 = "7758f495bb0461a7060bf90cb091b260332d609ceda5ced922975ce7afcf1ea0"
RETIRE_DECISIONS = {"graduate", "ship", "kill", "kill_after_readout"}
GRACE = timedelta(days=REVIEW_GRACE_DAYS + 1)


def normalize_owner(owner: str) -> str:
    """Ignore parenthetical annotations, case and whitespace runs."""
    while re.search(r"\([^()]*\)", owner):
        owner = re.sub(r"\([^()]*\)", " ", owner)
    return " ".join(owner.lower().split())


def owner_tokens(owner: str) -> tuple[str, ...]:
    """Split shared owners into distinct normalized lanes, preserving multiword names."""
    return tuple(dict.fromkeys(
        token.strip()
        for token in re.split(r"[/,&+|]|\s+and\s+", normalize_owner(owner))
        if token.strip()
    ))


def owner_backlog(registry: dict[str, Any], as_of: date | None = None) -> Counter[str]:
    """Count each debt row once per distinct normalized lane token, including shared owners."""
    current_date = as_of or datetime.now(timezone.utc).date()
    return Counter(
        owner
        for entry in registry.get("flags", [])
        if entry.get("lifecycle") == "rollout"
        and entry.get("decision") in {"pending", "undecided"}
        and isinstance(entry.get("owner"), str)
        and ("ramp" not in entry or ramp_due(entry) + timedelta(days=REVIEW_GRACE_DAYS) < current_date)
        for owner in owner_tokens(entry["owner"])
    )


def git(root: Path, *args: str) -> str:
    # Hooks can export a different repository selection to child Git commands.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True, timeout=30
    ).stdout


def base_file(root: Path, base: str, path: str) -> str | None:
    if not git(root, "ls-tree", "--name-only", base, "--", path):
        return None
    return git(root, "show", f"{base}:{path}")


def load_base_registry(content: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="omi-flag-base-") as directory:
        path = Path(directory) / "feature-flags.yaml"
        path.write_text(content, encoding="utf-8")
        return load_registry(path)


def added_read_keys(root: Path, base: str, reads: list[Read], known: set[str]) -> set[str]:
    changes = iter(git(root, "diff", "--name-status", "--find-renames", "-z", base, "--").split("\0"))
    previous_paths: dict[str, str | None] = {}
    for status in changes:
        if not status:
            break
        path = next(changes)
        if status.startswith("R"):
            previous_paths[next(changes)] = path
        else:
            previous_paths[path] = None if status == "A" else path
    for path in git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
        if path:
            previous_paths[path] = None
    by_path: dict[str, list[Read]] = {}
    for read in reads:
        if read.path in previous_paths:
            by_path.setdefault(read.path, []).append(read)
    added = set()
    for path, current_reads in by_path.items():
        old_path = previous_paths[path]
        if old_path is None or not relevant_code(old_path):
            added.update(read.key for read in current_reads)
            continue
        previous = git(root, "show", f"{base}:{old_path}")
        current = source_text(root, path)
        assert current is not None  # The global scan just read this file.
        # Align unchanged lines so adding lines above an existing reader does
        # not count as a new read. Compare extracted keys too, since a changed
        # constant can change the key read by an otherwise unchanged line.
        matching_lines = {
            new + offset + 1: old + offset + 1
            for old, new, count in SequenceMatcher(
                None, previous.splitlines(), current.splitlines(), autojunk=False
            ).get_matching_blocks()
            for offset in range(count)
        }
        existing = Counter((read.key, read.line) for read in extract_file_reads(old_path, previous, known, scan_all=True))
        for read in current_reads:
            identity = (read.key, matching_lines.get(read.line))
            if existing[identity]:
                existing[identity] -= 1
            else:
                added.add(read.key)
    return added


def parse_records(content: str, path: str, fields: set[str]) -> list[dict[str, Any]]:
    records = json.loads(content)
    if not isinstance(records, list) or any(
        not isinstance(record, dict) or record.keys() != fields for record in records
    ):
        raise ValueError(f"{path}: expected a list of records with fields {', '.join(sorted(fields))}")
    return records


def parse_baseline(content: str) -> dict[str, dict[str, str]]:
    baseline = {}
    for record in parse_records(content, BASELINE_PATH, {"key", "owner", "class", "due", "required_action"}):
        if any(not isinstance(value, str) or not value.strip() for value in record.values()):
            raise ValueError(f"{BASELINE_PATH}: expected nonempty text for each field")
        key = record["key"]
        if key in baseline or record["class"] not in {"deadline", "decided-read"}:
            raise ValueError(f"{BASELINE_PATH}: duplicate key or unknown class for {key}")
        date.fromisoformat(record["due"])
        baseline[key] = record
    return baseline


def parse_rulings(content: str) -> dict[str, tuple[str, date]]:
    rulings = {}
    for record in parse_records(content, RULINGS_PATH, {"keys", "decision_ref", "done_by"}):
        keys, reference, done_by = (record[field] for field in ("keys", "decision_ref", "done_by"))
        if (
            not isinstance(keys, list)
            or not keys
            or any(not isinstance(key, str) or not key.strip() for key in keys)
            or not isinstance(reference, str)
            or not reference.strip()
            or not isinstance(done_by, str)
        ):
            raise ValueError(f"{RULINGS_PATH}: require approved keys, a decision reference and an ISO done_by date")
        for key in keys:
            if key in rulings:
                raise ValueError(f"{RULINGS_PATH}: duplicate ruling for {key}")
            rulings[key] = (reference, date.fromisoformat(done_by))
    return rulings


def check_baseline(
    baseline: dict[str, dict[str, str]],
    previous_content: str | None,
    flags: dict[str, Any],
    base_flags: dict[str, Any],
    present: set[str],
    current_date: date,
    errors: list[str],
) -> None:
    if previous_content is None:
        canonical = json.dumps(baseline, sort_keys=True).encode()
        if hashlib.sha256(canonical).hexdigest() != BASELINE_SEED_SHA256:
            errors.append(
                f"{BASELINE_PATH}: baseline growth is forbidden and the initial snapshot must match the reviewed seed"
            )
        return
    previous = parse_baseline(previous_content)
    for key, record in baseline.items():
        if key not in previous:
            errors.append(f"{BASELINE_PATH}: baseline growth is forbidden ({key})")
        elif record != previous[key]:
            errors.append(f"{BASELINE_PATH}: retained baseline record must stay unchanged ({key})")
    for key in previous.keys() - baseline.keys():
        as_of = max(current_date, date.fromisoformat(previous[key]["due"]) + GRACE)
        if key in flags:
            still_broken = any(due + GRACE <= as_of for _, due in due_dates(flags[key]))
        else:
            still_broken = bool(present.intersection([key, *base_flags.get(key, {}).get("aliases", [])]))
        if still_broken:
            errors.append(f"{BASELINE_PATH}: cannot remove still-broken key {key}")


def check_settlements(registry, today, errors, *, base=None):
    """Audit all rows by default. In PRs ratchet against the merge base, like review expiry."""
    old = {row["key"]: row for row in base["flags"]} if base else {}
    former_dates = settlement_dates(base) if base else {}
    dates = settlement_dates(registry)
    for row in registry["flags"]:
        key = row["key"]
        previous = old.get(key)
        if previous and key in dates and row["created"] != previous["created"]:
            errors.append(f"{key}: cannot reset the shadow or partial rollout start")
        if key not in dates:
            if (
                key in former_dates
                and row.get("lifecycle") in {"rollout", "experiment"}
                and row.get("decision") not in SETTLED_DECISIONS
            ):
                errors.append(f"{key}: cannot drop partial before promotion or retirement")
            continue
        if date.fromisoformat(row["created"]) > today:
            errors.append(f"{key}: shadow or partial start cannot be in the future")
        due = dates[key]
        if today.isoformat() < due or previous == row:
            continue
        # Allow just the migration from a longer readout to the seven-day ceiling.
        if previous and row.get("shadow") and previous.get("shadow", {}).get("readout_by", "") > due:
            shortened = {**previous["shadow"], "readout_by": due}
            if row == {**previous, "shadow": shortened}:
                continue
        errors.append(f"{key}: promote or delete by {due} UTC (owner {row['owner']})")


def row_changed(row, previous):
    """Whether a PR changed the flag itself. Shortening its notes, to take a private
    figure out of this public file, does not reopen an overdue deadline."""
    if previous is None or len(row.get("notes", "")) >= len(previous.get("notes", "")):
        return row != previous
    return {**row, "notes": ""} != {**previous, "notes": ""}


def check_expiry(base, registry, today, errors, *, rulings=None, base_rulings=None):
    check_settlements(registry, today, errors, base=base)

    def effective_date(row, active_rulings, raw_due):
        ruling = (active_rulings or {}).get(row["key"])
        if ruling and raw_due < ruling[1] and today < ruling[1] + GRACE:
            return ruling[1]
        return raw_due

    def is_expired(row, active_rulings):
        review_due = effective_due(row) if row.get("review_by") else None
        delete_due = date.fromisoformat(row["delete_after"]) if row.get("delete_after") else None
        return any(
            effective_date(row, active_rulings, due) < today
            for due in (review_due, delete_due)
            if due is not None
        )

    def expired(rows, active_rulings):
        return {row["key"] for row in rows if is_expired(row, active_rulings)}

    old = {row["key"]: row for row in base["flags"]}
    current = {row["key"]: row for row in registry["flags"]}
    for key in sorted(current.keys() - old.keys()):
        row = current[key]
        if row.get("lifecycle") == "rollout" and row.get("auto_action") not in ("advance", "revert", "retire"):
            errors.append(f"{key}: new rollout needs auto_action (advance, revert or retire) at its deadline")

    old_overdue = expired(old.values(), base_rulings if base_rulings is not None else rulings)
    overdue = expired(current.values(), rulings)
    # Diff-scoped ratchet: fail only when this PR adds or modifies an expired row (never fail
    # unrelated PRs on untouched grandfathered rows rolling past midnight UTC).
    changed = sorted(key for key in overdue if key not in old_overdue or row_changed(current[key], old.get(key)))
    if changed:
        errors.append(
            f"{REGISTRY_PATH}: {len(overdue)} expired ({len(changed)} added or modified), retire {', '.join(changed)}. "
            "Remove readers and bindings first, then remove the row with "
            f"""vim +'/"key": *{json.dumps(changed[0])}/' +d {REGISTRY_PATH} """
            "and run python3 scripts/render_feature_flag_registry.py"
        )


def check_record_route(root, errors):
    import yaml

    overlay = root / "backend/deploy/runtime_env/prod.overlay.yaml"
    if not overlay.exists():
        return
    document = yaml.safe_load(overlay.read_text())
    services = document.get("overlay", {}).get("cloud_run", {}).get("services", {})
    for service, config in services.items():
        env = config.get("env", {})
        settlement = str(env.get("GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED", {}).get("value", "")).lower()
        if str(env.get("GO_BATCH_RECORD_WAL_ROUTE", {}).get("value", "")).strip().lower() == "on" and (
            settlement not in {"1", "true", "on"}
        ):
            errors.append(f"{overlay}: {service} must enable GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED "
                          "before routing Record WAL (#29267)")


def check_diff_rules(base: dict[str, Any], registry: dict[str, Any], errors: list[str]) -> None:
    base_flags = {entry["key"]: entry for entry in base["flags"]}
    for entry in registry["flags"]:
        key = entry["key"]
        if key not in base_flags:
            if ACCOUNT_OWNERS.intersection(owner_tokens(entry["owner"])):
                errors.append(f"{key}: owner names an account; name the owning lane or area")
            continue
        old = base_flags[key]
        # Like the ramp plan, the extension binds only while the row is still an open rollout.
        if (
            "extension" in old
            and _ramp_applies_to(entry)
            and old["extension"]["until"] != entry.get("extension", {}).get("until")
        ):
            errors.append(f"{key}: second extension refused: ramp or retire")
        if old.get("ramp", {}).get("done_by") and "ramp" not in entry and _ramp_applies_to(entry):
            errors.append(f"{key}: ramp deadline removed; keep the plan, ramp, or retire")
        for previous, current in (
            (old.get("review_by"), entry.get("review_by")),
            (old.get("ramp", {}).get("done_by"), entry.get("ramp", {}).get("done_by")),
        ):
            if previous and current and date.fromisoformat(current) > date.fromisoformat(previous):
                errors.append(f"{key}: due date moved later without an extension; add extension: instead")


def check_owner_backlog(
    base: dict[str, Any], registry: dict[str, Any], current_date: date, errors: list[str], warnings: list[str]
) -> None:
    base_keys = {entry["key"] for entry in base["flags"]}
    counts = owner_backlog(base, current_date)
    # One expired ramp already blocks another rollout for its owner. Legacy
    # rows without a ramp use their review deadline, including extensions.
    overdue = {
        owner
        for row in base["flags"]
        if row["lifecycle"] == "rollout" and row["decision"] in {"pending", "undecided"}
        and (ramp_due(row) if "ramp" in row else effective_due(row)) + GRACE <= current_date
        for owner in owner_tokens(row["owner"])
    }
    added_debt = owner_backlog(
        {"flags": [entry for entry in registry["flags"] if entry["key"] not in base_keys]}, current_date
    )
    for entry in registry["flags"]:
        if entry["key"] in base_keys or entry["lifecycle"] != "rollout":
            continue
        for owner in owner_tokens(entry["owner"]):
            if (owner not in overdue and counts[owner] < MAX_UNRAMPED_PER_OWNER
                    and counts[owner] + added_debt[owner] <= MAX_UNRAMPED_PER_OWNER):
                continue
            message = (
                f"{entry['key']}: owner={owner} had {counts[owner]} unramped flags at merge-base "
                f"(cap {MAX_UNRAMPED_PER_OWNER}); ramp or retire before adding"
            )
            if owner in overdue and counts[owner] < MAX_UNRAMPED_PER_OWNER:
                message = f"{entry['key']}: owner={owner} has an overdue rollout; ramp or retire before adding"
            elif counts[owner] < MAX_UNRAMPED_PER_OWNER:
                message = (
                    f"{entry['key']}: owner={owner} would have {counts[owner] + added_debt[owner]} unramped flags "
                    f"after this diff (cap {MAX_UNRAMPED_PER_OWNER}); ramp or retire before adding"
                )
            exception = OWNER_BACKLOG_EXCEPTIONS.get(owner)
            # An exception may name the only keys it admits (comma-separated); others still hit the cap.
            if exception is not None and "keys" in exception:
                if entry["key"] not in {key.strip() for key in exception["keys"].split(",")}:
                    exception = None
            if exception is None:
                errors.append(message)
                continue
            try:
                expires = date.fromisoformat(exception["expires"])
                reason = exception["reason"].strip()
                if not reason:
                    raise ValueError("empty reason")
            except (KeyError, TypeError, ValueError, AttributeError):
                errors.append(f"owner_backlog_exceptions[{owner}] requires an ISO expires date and nonempty reason")
                continue
            if current_date > expires:
                errors.append(f"owner backlog exception expired {expires}: {message}")
            else:
                warnings.append(f"WARNING: owner backlog exception expires {expires}: {message} ({reason})")


def budget_deadlines(root: Path, current_date: date) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Owned flag budget rows whose ``review_by`` is at most three days ahead, and those already past it.

    Reported only (``FLAG_BUDGET_DUE_SOON`` / ``FLAG_BUDGET_PAST_DUE``), never an error: the date lapses at
    midnight UTC on every branch at once, so failing on it turned main and all open PRs red for changes that did
    not touch the row. ``backend/tests/unit/test_flag_budget.py`` owns the schema and the budget arithmetic.
    """
    path = root / BUDGET_PATH
    if not path.is_file():
        return [], []
    names = json.loads(path.read_text(encoding="utf-8")).get("names", {})
    soon: list[dict[str, str]] = []
    past: list[dict[str, str]] = []
    for name, entry in sorted(names.items()):
        if "seeded" in entry or "replaces" in entry:
            continue  # a budget slot, not a dated exception
        try:
            review_by = date.fromisoformat(entry.get("review_by", ""))
        except (TypeError, ValueError):
            continue
        row = {"name": name, "owner": str(entry.get("owner", "")).strip(), "review_by": str(review_by)}
        if review_by < current_date:
            past.append(row)
        elif review_by <= current_date + timedelta(days=3):
            soon.append(row)
    return soon, past


def load_admission(root: Path, errors: list[str]) -> dict[str, Any] | None:
    """The admission baseline, which arms the admission gate; the product repository must carry it."""
    path = root / ADMISSION_BASELINE_PATH
    if path.is_file():
        return parse_admission_baseline(path.read_text(encoding="utf-8"))
    if root == ROOT.resolve():
        errors.append(f"{ADMISSION_BASELINE_PATH}: missing committed admission baseline")
    return None


def load_base_admission(
    root: Path, base_sha: str, admission: dict[str, Any] | None, errors: list[str]
) -> dict[str, Any] | None:
    content = base_file(root, base_sha, ADMISSION_BASELINE_PATH)
    if content is None:
        return None
    if admission is None:
        errors.append(f"{ADMISSION_BASELINE_PATH}: removing the admission baseline is forbidden")
    return parse_admission_baseline(content)


def base_read_keys(root: Path, base_sha: str, candidates: set[str], known: set[str]) -> set[str]:
    """The candidate keys a flag-read site already reads in the merge-base tree.

    Seeding the admission baseline must not grandfather a read the same diff adds, so each candidate
    is proven against the base blobs of the relevant files whose text names it.
    """
    if not candidates:
        return set()
    needles = sorted({key.split(".", 1)[1] if key.startswith(f"{LEVERS_ENV}.") else key for key in candidates})
    patterns = [arg for needle in needles for arg in ("-e", needle)]
    result = subprocess.run(
        ["git", "grep", "-l", "-F", *patterns, base_sha, "--"],
        cwd=root,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode not in (0, 1):
        raise subprocess.SubprocessError(f"git grep at {base_sha}: {result.stderr.strip()}")
    paths = [
        path
        for line in result.stdout.splitlines()
        if relevant_code(path := line.split(":", 1)[1] if line.startswith(f"{base_sha}:") else line)
    ]
    if not paths:
        return set()
    # One cat-file process for every blob: a git process per file costs seconds on a wide seed.
    blobs = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=root,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        input="".join(f"{base_sha}:{path}\n" for path in paths).encode(),
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    found: set[str] = set()
    offset = 0
    for path in paths:
        header_end = blobs.index(b"\n", offset)
        size = int(blobs[offset:header_end].split()[2])
        text = blobs[header_end + 1 : header_end + 1 + size].decode("utf-8", errors="replace")
        offset = header_end + 2 + size
        found.update(read.key for read in extract_file_reads(path, text, known, scan_all=True))
    return found & candidates


# Count each live spelling once, including aliases and grandfathered code-only reads.
GO_BATCH_CAP = 12


def check_go_batch_cap(keys: set[str], errors: list[str]) -> None:
    count = sum(key.startswith("GO_BATCH_") for key in keys)
    if count > GO_BATCH_CAP:
        errors.append(f"GO_BATCH_* flag cap exceeded ({count}/{GO_BATCH_CAP}): retire an existing flag and its reads")


def refused_rule_keys() -> dict[str, str]:
    """REFUSED_FLAG_RULES by file path: a plain ``config`` import would depend on the caller's sys.path."""
    spec = importlib.util.spec_from_file_location("refused_flag_rules", ROOT / REFUSED_RULES_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.REFUSED_FLAG_RULES


def check_refused_rules(root: Path, registry: dict[str, Any], errors: list[str]) -> None:
    """No registry row, seed, sync or deploy setting may plan a rule for a refused key."""
    refused = refused_rule_keys()
    for entry in registry["flags"]:
        for key in sorted({entry["key"], *entry.get("aliases", [])} & refused.keys()):
            if entry.get("posthog", {}).get("row") != "absent":
                errors.append(
                    f"{key}: posthog row must be absent; a rule reads as false on every phone outside it, "
                    f"even when inactive, and {refused[key]} ({REFUSED_RULES_PATH})"
                )
            if "ramp" in entry:
                errors.append(f"{key}: ramp plans a rule that must not exist ({REFUSED_RULES_PATH})")
    search = subprocess.run(
        ["git", "grep", "-n", "--untracked", "-I", "-F", *(f"-e{key}" for key in refused), "--", *RULE_SOURCES],
        cwd=root,
        capture_output=True,
        text=True,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    )
    if search.returncode > 1:
        errors.append(f"cannot search for refused flag keys: {search.stderr.strip()}")
    for hit in search.stdout.splitlines():
        path, line, text = hit.split(":", 2)
        if path in {REGISTRY_PATH, ADMISSION_BASELINE_PATH} or Path(path).name.startswith("test_"):
            continue
        for key in refused:
            if key in text:
                errors.append(f"{path}:{line}: names {key}, which must never get a rule ({REFUSED_RULES_PATH})")


def known_keys(registry: dict[str, Any]) -> set[str]:
    return (
        {entry["key"] for entry in registry["flags"]}
        | {alias for entry in registry["flags"] for alias in entry.get("aliases", [])}
        | {entry["key"] for entry in registry["ignore"]}
        | {entry["key"] for entry in registry["retired"]}
    )


def write_admission_baseline(root: Path) -> None:
    """Regenerate the admission baseline from the registry and code; the merge-base copy still caps it."""
    registry = load_registry(root / REGISTRY_PATH)
    known = known_keys(registry)
    unregistered = {read.key for read in extract_code_reads(root, known) if read.key not in known}
    (root / ADMISSION_BASELINE_PATH).write_text(
        render_admission_baseline(admission_snapshot(registry, unregistered)), encoding="utf-8"
    )


def check_fast(root: Path, changed_files: list[str], base: str, *, as_of: date | None = None) -> list[str]:
    """Pre-push tier: the admission gate on registry rows, and new reads in the changed files only."""
    current_date = as_of or datetime.now(timezone.utc).date()
    registry = load_registry(root / REGISTRY_PATH)
    errors = validate_registry(registry, root=root, as_of=current_date)
    if errors:
        return errors
    check_refused_rules(root, registry, errors)
    admission = load_admission(root, errors)
    try:
        base_sha = git(root, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    except subprocess.SubprocessError as error:
        return [*errors, f"cannot resolve base {base}: {error}"]
    base_content = base_file(root, base_sha, REGISTRY_PATH)
    base_registry = load_base_registry(base_content) if base_content is not None else None
    if base_registry is None:
        check_settlements(registry, current_date, errors)
    else:
        rulings_path = root / RULINGS_PATH
        rulings = parse_rulings(rulings_path.read_text(encoding="utf-8")) if rulings_path.is_file() else {}
        old_rulings = parse_rulings(base_file(root, base_sha, RULINGS_PATH) or "[]")
        check_expiry(base_registry, registry, current_date, errors, rulings=rulings, base_rulings=old_rulings)
    previous = load_base_admission(root, base_sha, admission, errors)
    known = known_keys(registry)
    if admission is not None:
        base_flags = {entry["key"]: entry for entry in base_registry["flags"]} if base_registry else None
        errors.extend(admission_errors(registry, admission, base_flags=base_flags, as_of=current_date))
        seeded = (
            base_read_keys(root, base_sha, set(admission["unregistered_reads"]), known)
            if previous is None and base_registry is not None
            else None
        )
        errors.extend(
            admission_baseline_errors(
                admission, previous, base_registry, registry, present=None, known=known, base_reads=seeded
            )
        )
    grandfathered = set(admission["unregistered_reads"]) if admission else set()
    for path in changed_files:
        if not relevant_code(path):
            continue
        text = source_text(root, path)
        if text is None:
            continue
        for read in extract_file_reads(path, text, known):
            if read.key not in known and read.key not in grandfathered:
                errors.append(f"{read.path}:{read.line}: unregistered feature flag: {read.key}")
    return sorted(set(errors))


def check(root: Path, *, check_render: bool = True, as_of: date | None = None) -> tuple[list[str], list[str]]:
    current_date = as_of or datetime.now(timezone.utc).date()
    registry_path = root / REGISTRY_PATH
    registry = load_registry(registry_path)
    errors = validate_registry(registry, root=root, as_of=current_date)
    if errors:
        return errors, []
    check_refused_rules(root, registry, errors)
    check_record_route(root, errors)
    for owner, count in sorted(owner_backlog(registry, current_date).items()):
        print(f"FLAG_OWNER_BACKLOG owner={owner} unramped={count}")
    warnings: list[str] = []
    baseline_path = root / BASELINE_PATH
    baseline = parse_baseline(baseline_path.read_text(encoding="utf-8")) if baseline_path.is_file() else {}
    rulings_path = root / RULINGS_PATH
    rulings = parse_rulings(rulings_path.read_text(encoding="utf-8")) if rulings_path.is_file() else {}
    if root == ROOT.resolve() and not baseline_path.is_file():
        errors.append(f"{BASELINE_PATH}: missing committed baseline")
    admission = load_admission(root, errors)
    mirror = root / SETTLEMENT_PATH
    if root == ROOT.resolve() or mirror.is_file():
        if not mirror.is_file() or mirror.read_text(encoding="utf-8") != render_settlements(registry):
            errors.append(f"{SETTLEMENT_PATH}: settlement drift; run python3 scripts/render_shadow_expiry.py")
    expiry_path = root / SHADOW_EXPIRY_PATH
    if expiry_path.is_file() or shadow_expiry(registry):
        current = expiry_path.read_text(encoding="utf-8") if expiry_path.is_file() else ""
        if current != render_shadow_expiry(registry):
            errors.append(f"{SHADOW_EXPIRY_PATH}: shadow expiry table drift; regenerate with python3 scripts/render_shadow_expiry.py")
    flags = {entry["key"]: entry for entry in registry["flags"]}
    for key, expected in parser_defaults(root).items():
        if key in flags and flags[key]["fail"] != expected:
            errors.append(f"{key}: fail must be {expected} for the shared boolean parser; regenerate the registry")
    grandfathered = sum(
        1
        for entry in registry["flags"]
        if _ramp_applies_to(entry) and date.fromisoformat(entry["created"]) < RAMP_REQUIRED_FROM and "ramp" not in entry
    )
    if grandfathered:
        warnings.append(
            f"WARNING: {grandfathered} grandfathered pending/undecided rollout rows lack ramp "
            f"(created before {RAMP_REQUIRED_FROM.isoformat()})"
        )
    else:
        warnings.append(f"Grandfathered pending/undecided rollout rows without ramp: 0 (cutoff {RAMP_REQUIRED_FROM})")
    alias_to_key = {alias: entry["key"] for entry in registry["flags"] for alias in entry.get("aliases", [])}
    ignored = {entry["key"] for entry in registry["ignore"]}
    retired = {entry["key"] for entry in registry["retired"]}
    known = set(flags) | set(alias_to_key) | ignored | retired
    reads = extract_code_reads(root, known)
    present = {read.key for read in reads}
    check_go_batch_cap(set(flags) | set(alias_to_key) | present, errors)
    # A baseline row exists to grandfather a live flag's past-due deadline. Once the key is
    # retired or gone from the registry (and nothing reads it), the row is stale: delete it.
    for key in sorted(baseline.keys() - flags.keys()):
        if key in retired:
            errors.append(f"{BASELINE_PATH}: stale row for retired key {key}; delete it")
        elif key not in present:
            errors.append(f"{BASELINE_PATH}: stale row for {key}, which is absent from {REGISTRY_PATH}; delete it")
    # With no comparison available, enforce deadlines on all rows. The
    # committed baseline requires a merge-base for its shrink-only contract.
    touched = set(flags)
    removed_baseline_rows: dict[str, Any] = {}
    base: dict[str, Any] | None = None
    base_flags: dict[str, Any] | None = None
    previous_admission: dict[str, Any] | None = None
    try:
        base_sha = git(root, "merge-base", "HEAD", "origin/main").strip()
        base_content = base_file(root, base_sha, REGISTRY_PATH)
        if base_content is None:
            raise ValueError(f"{REGISTRY_PATH} is absent at {base_sha}")
        base = load_base_registry(base_content)
        base_flags = {entry["key"]: entry for entry in base["flags"]}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        message = f"cannot load registry at merge-base with origin/main: {error}"
        if baseline_path.is_file() or root == ROOT.resolve():
            errors.append(message)
        else:
            warnings.append(f"WARNING: registry diff rules and owner backlog gate skipped: {message}")
    else:
        previous_admission = load_base_admission(root, base_sha, admission, errors)
        old_rulings = parse_rulings(base_file(root, base_sha, RULINGS_PATH) or "[]")
        check_expiry(base, registry, current_date, errors, rulings=rulings, base_rulings=old_rulings)
        check_diff_rules(base, registry, errors)
        check_owner_backlog(base, registry, current_date, errors, warnings)
        old_baseline = base_file(root, base_sha, BASELINE_PATH)
        if old_baseline is not None or baseline_path.is_file():
            check_baseline(baseline, old_baseline, flags, base_flags, present, current_date, errors)
        touched = {
            key
            for key, entry in flags.items()
            if row_changed(entry, base_flags.get(key)) or rulings.get(key) != old_rulings.get(key)
        }
        touched.update(alias_to_key.get(key, key) for key in added_read_keys(root, base_sha, reads, known))
        # Retain the prior deadlines in the report when a still-read baseline row is removed.
        for key in baseline.keys() & (base_flags.keys() - flags.keys()):
            entry = base_flags[key]
            if present.intersection([key, *entry.get("aliases", [])]):
                errors.append(f"{BASELINE_PATH}: cannot remove the registry row for still-read baseline key {key}")
                removed_baseline_rows[key] = entry
                touched.add(key)
    if base is None:
        check_settlements(registry, current_date, errors)
    for key in rulings.keys() - flags.keys():
        errors.append(f"{RULINGS_PATH}: unknown flag key {key}")
    grandfathered_reads: set[str] = set()
    if admission is not None:
        grandfathered_reads = set(admission["unregistered_reads"])
        seeded = (
            base_read_keys(root, base_sha, grandfathered_reads, known)
            if previous_admission is None and base is not None
            else None
        )
        errors.extend(admission_errors(registry, admission, base_flags=base_flags, as_of=current_date))
        errors.extend(
            admission_baseline_errors(
                admission, previous_admission, base, registry, present=present, known=known, base_reads=seeded
            )
        )
    for read in reads:
        if read.key in retired:
            errors.append(f"{read.path}:{read.line}: retired name reintroduced: {read.key}")
        elif read.key not in known and read.key not in grandfathered_reads:
            errors.append(f"{read.path}:{read.line}: unregistered feature flag: {read.key}")
    for key in sorted(set(flags) | set(alias_to_key)):
        if key not in present:
            errors.append(f"stale registry entry: delete it or restore the read: {key}")
    declarations = extract_deploy_declarations(root) + extract_action_declarations(root)
    for declared in declarations:
        if declared.key not in known:
            errors.append(f"{declared.path}:{declared.line}: undeclared registry flag: {declared.key}")
        elif declared.key in retired:
            errors.append(f"{declared.path}:{declared.line}: retired name redeclared: {declared.key}")

    duplicate_sources = duplicate_declaration_sources(declarations)
    for (key, _platform, workload, environment), sources in duplicate_sources.items():
        errors.append(
            f"duplicate declaration: {key} for {workload}/{environment} appears in {', '.join(sources)}: keep one source, "
            "or declare it in the manifest gke section that validates this chart"
        )

    doc = root / "backend/docs/feature-flag-registry.md"
    if check_render:
        old = doc.read_text(encoding="utf-8") if doc.is_file() else ""
        match = AS_OF.search(old)
        if match is None:
            errors.append(
                f"{doc.relative_to(root)}: missing committed as-of header; regenerate with python3 scripts/render_feature_flag_registry.py --as-of 2026-09-24"
            )
        else:
            as_of = date.fromisoformat(match[1])
            from render_feature_flag_registry import render

            fresh = render(root, registry, as_of)
            if old != fresh:
                errors.append(
                    f"{doc.relative_to(root)}: rendered doc drift; regenerate with python3 scripts/render_feature_flag_registry.py --as-of {as_of.isoformat()}"
                )
    in_grace_rows: set[str] = set()
    beyond_grace_rows: set[str] = set()
    dark_over_14d = 0
    baseline_overdue = set()
    for key, due in sorted(settlement_dates(registry).items()):
        if due <= current_date.isoformat():
            print("FLAG_PAST_DUE " + json.dumps({
                "key": key, "owner": flags[key]["owner"], "kind": "settlement", "due": due, "breaks": due,
                "class": "deadline", "required_action": "promote or delete", "baseline": False,
            }))
    for key, entry in sorted((flags | removed_baseline_rows).items()):
        owner = entry["owner"]
        if entry["lifecycle"] == "rollout" and entry["decision"] in {"keep", "with_legacy"}:
            warnings.append(f"{key}: rollout row decided keep; relabel config_switch or ops_kill")
        if (
            _ramp_applies_to(entry)
            and entry["fail"] == "closed"
            and date.fromisoformat(entry["created"]) + timedelta(days=14) < current_date
        ):
            dark_over_14d += 1
        ruling = rulings.get(key)
        decided_read = entry["decision"] in RETIRE_DECISIONS and (
            key in present or any(alias in present for alias in entry.get("aliases", []))
        )
        for kind, due in due_dates(entry):
            if ruling and due < ruling[1] and current_date < ruling[1] + GRACE:
                due = ruling[1]
            breaks = due + GRACE
            if current_date < breaks <= current_date + timedelta(days=3):
                print(f"FLAG_DUE_SOON key={key} owner={owner} kind={kind} due={due} breaks={breaks}")
            if due < current_date < breaks:
                in_grace_rows.add(key)
                warnings.append(
                    f"WARNING: {kind} passed but remains within the {REVIEW_GRACE_DAYS}-day grace: "
                    f"{key} (due {due}, owner {owner})"
                )
            elif current_date >= breaks:
                beyond_grace_rows.add(key)
                if decided_read:
                    action = "retire the code path"
                    message = f"{key} decided {entry['decision']} but code still reads it (due {due}): {action}"
                else:
                    action = "ramp or retire" if "extension" in entry else "ramp, retire, or add one extension"
                    field = "due" if kind == "review" else "done_by"
                    message = (
                        f"{kind} overdue beyond the {REVIEW_GRACE_DAYS}-day grace: {key} "
                        f"({field} {due}, owner {owner}): ramp, retire, or add one extension"
                    )
                if key in touched:
                    errors.append(message)
                if key in baseline:
                    baseline_overdue.add(key)
                print(
                    "FLAG_PAST_DUE "
                    + json.dumps(
                        {
                            "key": key,
                            "owner": owner,
                            "kind": kind,
                            "due": str(due),
                            "breaks": str(breaks),
                            "class": "decided-read" if decided_read else "deadline",
                            "required_action": action,
                            "baseline": key in baseline,
                        }
                    )
                )
    budget_soon, budget_past = budget_deadlines(root, current_date)
    for row in budget_soon:
        print("FLAG_BUDGET_DUE_SOON " + json.dumps(row))
    for row in budget_past:
        print("FLAG_BUDGET_PAST_DUE " + json.dumps(row))
    if baseline_path.is_file():
        print(f"FLAG_BASELINE_DEBT n={len(baseline)} past_due={len(baseline_overdue)}")
    print(f"FLAG_OVERDUE_COUNT n={len(in_grace_rows - beyond_grace_rows)}")
    print(f"FLAG_DARK_OVER_14D n={dark_over_14d}")
    return sorted(set(errors)), warnings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--audit-expiry", action="store_true", help="check all shadow and partial deadlines, including unchanged rows")
    parser.add_argument("--skip-render", action="store_true")
    parser.add_argument("--as-of", type=date.fromisoformat, help="YYYY-MM-DD; defaults to today")
    parser.add_argument("--changed-files", type=Path, help="pre-push tier: newline-separated changed paths")
    parser.add_argument("--base", help="pre-push tier: the base revision the changed files are measured from")
    parser.add_argument(
        "--write-admission-baseline",
        action="store_true",
        help=f"regenerate {ADMISSION_BASELINE_PATH}; the merge-base copy still refuses any growth",
    )
    args = parser.parse_args()
    if args.audit_expiry:
        registry = load_registry(args.root / REGISTRY_PATH)
        today = args.as_of or datetime.now(timezone.utc).date()
        errors = validate_registry(registry, root=args.root, as_of=today)
        if not errors:
            check_settlements(registry, today, errors)
        for error in errors:
            print(error, file=sys.stderr)
        print(f"feature-flag expiry: {len(errors)} errors")
        return int(bool(errors))
    if args.write_admission_baseline:
        write_admission_baseline(args.root.resolve())
        return 0
    if args.changed_files is not None:
        changed = [line.strip() for line in args.changed_files.read_text(encoding="utf-8").splitlines() if line.strip()]
        try:
            errors = check_fast(args.root.resolve(), changed, args.base or "origin/main", as_of=args.as_of)
        except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as error:
            print(f"feature-flag admission: {error}", file=sys.stderr)
            return 1
        for error in errors:
            print(error, file=sys.stderr)
        if errors:
            return 1
        print("feature-flag admission: OK")
        return 0
    try:
        errors, warnings = check(args.root.resolve(), check_render=not args.skip_render, as_of=args.as_of)
        sys.stdout.flush()
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as error:
        print(f"feature-flag registry: {error}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(warning, file=sys.stderr)
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print("feature-flag registry: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

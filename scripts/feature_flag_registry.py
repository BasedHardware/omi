from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:  # only deploy-declaration parsing needs PyYAML; the pre-push admission tier runs on bare stdlib python3
    import yaml
except ModuleNotFoundError:  # pragma: no cover - exercised by the stdlib-only fixture
    yaml = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github/scripts"))
from run_checks import _parse_yaml_subset, head_tree_paths

KINDS = {"env", "posthog", "bundle", "server_capability", "build_define", "firestore", "hardcoded"}
LIFECYCLES = {"experiment", "rollout", "ops_kill", "config_switch"}
SURFACES = {"backend", "macos", "windows", "web-app", "web-admin", "web-frontend", "mobile", "llm-gateway"}
FAILS = {"open", "closed", "inverted"}
DECISIONS = {"pending", "graduate", "ship", "kill", "kill_after_readout", "keep", "with_legacy"}
SETTLED_DECISIONS = {"graduate", "ship", "kill"}
TERMINALS = {"on", "off", "keep", "undecided"}
REVIEW_GRACE_DAYS = 7
RAMP_REQUIRED_FROM = date(2026, 10, 21)
# R-20261222-04: created is day zero. Review and ramp grace never extend a shadow or partial rollout.
SHADOW_REQUIRED_FROM = date(2026, 11, 28)
EXPIRY_DAYS = 7
# A reviewed ruling must explicitly name the key, reason and fixed end. No generic review extensions.
EXPIRY_RULINGS: dict[str, tuple[str, str, date]] = {}
PARTIAL_KEY = re.compile(
    r"(?:^|[_-])(?:shadow|partial)(?:[_-]|$)|_(?:MODE|PERCENT|OWNERS|OWNER_KEYS?|UID_ALLOWLIST|UID_SHA256S|COHORT)$",
    re.I,
)
# Existing nonstandard shadows predate explicit partial markers.
LEGACY_SHADOW_KEYS = {"capture-stall-nudge-v1", "LADDER_V1_LANE_METERING_ENABLED"}
SETTLEMENT_PATH = "config/feature-flag-settlements.json"
# Only refactor_modes families (*_MODE) expire through the table; other shadow readers are
# covered by the kill-still-serving watchdog (omi-workspace infra/rollout/bin/killed_flags_serving.py).
SHADOW_KEY = re.compile(r"_MODE$")
SHADOW_METRIC = re.compile(r"^[A-Za-z_][A-Za-z0-9_:.]*$")
SHADOW_EXPIRY_PATH = "backend/config/shadow_expiry.py"
# R-20261230-06: a backend-only reliability experiment names its test up front and stops at expires_at.
# Only names that module reads can stop by themselves, so experiments with other readers keep their own rules.
RELIABILITY_EXPERIMENTS_PATH = "backend/config/reliability_experiments.py"
RELIABILITY_NAME = re.compile(r"""^[A-Z0-9_]+_FLAG_KEY = ['"]([^'"]+)['"]$""", re.M)
SCORED_EXPERIMENT_FROM = date(2026, 12, 31)
EXPERIMENT_MAX_DAYS = 14
# DEC-BTR-001 keeps these two fail-closed allocation controls as permanent
# ops_kill flags: production declares 100 explicitly and zero withdraws the leg.
OPS_KILL_DEFAULT_OFF_ALLOWLIST = frozenset({
    "PARAKEET_STREAM_ALLOCATION_PERCENT",
    "PARAKEET_WINDOW_ALLOCATION_PERCENT",
})


# readout: an experiment assigned outside PostHog (Omi flag store, Superwall) keeps a PostHog row only
# for its Experiment results view; the row stays at 0% and nothing evaluates it.
POSTHOG_ROLES = {"enable", "kill", "exposure", "payload", "readout"}
FLAG_SUFFIX = re.compile(r"(?:_ENABLED|_MODE|_KILL_SWITCH|_COHORT|_PERCENT|_PAUSED|_STOP|_SHADOW(?:_[A-Z0-9]+)?)$")
SWIFT_FLAG = re.compile(
    r'\bstatic\s+let\s+\w*(?:flagName|FlagName|FlagKey|Flag|enabledFlag|killSwitchFlag|enableFlag)\s*=\s*"([^"\n]+)"'
)
SWIFT_LITERAL = re.compile(r'\bisFeatureEnabled\s*\(\s*"([^"\n]+)"')
SWIFT_RUNTIME_ENV = re.compile(r'\bProcessInfo\.processInfo\.environment\s*\[\s*"([A-Z][A-Z0-9_]*)"\s*\]')
SWIFT_STRING_CONSTANT = re.compile(r'\bstatic\s+let\s+([A-Za-z_]\w*)\s*=\s*"([^"\n]+)"')
SWIFT_POSTHOG_CONSTANT_READ = re.compile(r'\bgetFeatureFlag\s*\(\s*(?:Self\.)?([A-Za-z_]\w*)\s*[,)]')
SWIFT_HEADER = re.compile(
    r'\blet\s+(?:canonicalLifecycleExposed|deviceScopeSupported|defaultDeleteSupported|beliefEnabled)Header\s*=\s*"(X-Omi-[^"\n]+)"'
)
SWIFT_HARDCODED = re.compile(
    r'\bstatic\s+var\s+(isWorkstreamPoolingEnabled|isProactiveCandidatesEnabled|isEnabled)\s*:'
)
DART_DEFINITION = re.compile(r"\bExperimentDefinition(?:<[^>]+>)?\s*\(\s*key\s*:\s*['\"]([^'\"\n]+)['\"]")
DART_MASTER = re.compile(r"\b(?:enabledFlag|killSwitchFlag)\s*=\s*['\"]([^'\"\n]+)['\"]")
BUILD_DEFINE = re.compile(r"\b(?:import\.meta\.env\.VITE_ENABLE_|process\.env\.NEXT_PUBLIC_ENABLE_)([A-Z0-9_]+)")
# PostHog keys on TypeScript clients: `static readonly enabledFlag = 'web-…'`.
TS_POSTHOG_FLAG = re.compile(r"\b(?:enabledFlag|killSwitchFlag)\s*=\s*['\"]([^'\"\n]+)['\"]")
# Cataloged server-side Node switches are runtime env reads, not build defines.
# Restrict discovery to known names so this does not re-inventory every legacy
# private Node setting while registering a new runtime switch.
NODE_RUNTIME_ENV = re.compile(r"\bprocess\.env\.((?!NEXT_PUBLIC_)[A-Z][A-Z0-9_]*)")
# Go and app-wide Dart reads (dark-code ruling, David 2026-12-18): runtime env and build defines whose
# name follows the flag naming convention, plus the client `_off` kill-switch suffix.
CLIENT_FLAG_SUFFIX = re.compile(FLAG_SUFFIX.pattern[:-2] + r"|_OFF|_DISABLED)$")
# Go services read env vars via os.Getenv/LookupEnv, local wrappers (get, env, lookup, value, percent,
# defaultOn/defaultOff, *Env / env*), optional leading lookup/map arg (intEnv(lookup, "KEY", ...),
# defaultOn(env, "KEY")), or map indexing (env["KEY"]).
GO_ENV_READ = re.compile(
    r"(?:"
    r"\b(?:os\.(?:Getenv|LookupEnv)"
    r"|(?:get|env|lookup|getenv|value|percent|hours|positive|optionalEnv|defaultOn|defaultOff)"
    r"|(?:env|lookup|get|getEnv|must|default)[A-Z]\w*"
    r"|[a-z]\w*Env)"
    r'\s*\(\s*(?:[\w.]+\s*,\s*)?"([A-Z][A-Z0-9_]*)"\s*[,)]'
    r'|\b(?:env|environ)\s*\[\s*"([A-Z][A-Z0-9_]*)"\s*\]'
    r")"
)
# Go env key constants passed indirectly to lookup(key) (e.g. homemode.EnvIndexEnabled = "OMI_...").
# Only counted as reads when the constant identifier is actually referenced alongside an env lookup.
GO_ENV_CONST = re.compile(
    r'(?:^|\b(?:const|var)\s+)\s*([Ee]nv\w*|\w*Env\w*|\w*Flag\w*)\s*(?:string\s*)?=\s*"([A-Z][A-Z0-9_]*)"',
    re.MULTILINE,
)
GO_LOOKUP_CALL = re.compile(
    r"\b(?:os\.(?:Getenv|LookupEnv)|(?:get|env|lookup|getenv|value|percent|hours|positive|optionalEnv)|(?:env|lookup|get|getEnv|must)[A-Z]\w*)\s*\("
)
# A Go worker's Omi flag store rule: a named constant passed to syncreceipts.FlagEnabled.
GO_STORE_FLAG = re.compile(r'\bconst\s+(\w*Flag)\s*=\s*"([a-z][a-z0-9_-]*)"')
DART_ENV_READ = re.compile(r"\b(?:bool|String|int)\.fromEnvironment\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]")
DART_FLAG_READ = re.compile(
    r"\b(?:isFeatureEnabled|getFeatureFlagVariant|getFeatureFlagPayload|getFeatureFlag)\s*\(\s*['\"]([^'\"\n]+)['\"]"
)
DART_GENERATED = (".g.dart", ".freezed.dart", ".gr.dart", ".mocks.dart", ".config.dart")
# Sub-keys of the FIRESTORE_READ_LEVERS env are flags too; each reads as FIRESTORE_READ_LEVERS.<lever>.
LEVERS_PATH = "backend/config/firestore_read_levers.py"
LEVERS_ENV = "FIRESTORE_READ_LEVERS"
LEVER_TABLES = ("KNOWN_LEVERS", "DEFAULT_PERCENTAGES")

# Admission gate (dark-code ruling, David 2026-12-18). A row outside the frozen admission baseline
# may default off only with typed human intent or an executable rollout; config_switch never.
ADMISSION_BASELINE_PATH = "config/feature-flag-admission-baseline.json"
ADMISSION_SECTIONS = ("fail_closed", "owners", "unregistered_reads")
CANONICAL_OWNERS = frozenset({
    "Goal: Pipeline",
    "Goal: Margin",
    "Goal: Churn",
    "Goal: Conversion",
    "Release",
    "Flow",
    "Security",
    "Infra",
    "Mobile",
    "Desktop",
    "Web",
    "Hardware",
    "Platform",
    "Data",
    "Product",
})
INTENTS = frozenset({"cohort_feature", "experiment", "human_dark"})
COHORT_INTENTS = frozenset({"cohort_feature", "experiment"})
APPROVAL_REF = re.compile(
    r"(?:event:ev-[0-9a-f]{8,}"
    r"|anx:\S+"
    r"|https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:pull|issues)/\d+"
    r"|(?:ruling:)?R-\d{8}-\d{2})"
)
HUMAN_DARK_APPROVAL_REF = re.compile(
    r"(?:event:ev-[0-9a-f]{8,}|(?:ruling:)?R-\d{8}-\d{2})"
)
ACTIVATIONS = frozenset({"auto_open_on_deploy"})
PROMQL = re.compile(
    r"\b(?:sum|rate|irate|increase|count|avg|min|max|histogram_quantile|delta|topk|bottomk|count_over_time)\s*\("
    r"|\b[a-zA-Z_:][a-zA-Z0-9_:]*_[a-zA-Z0-9_:]+\s*\{"
)
FLAG_EVALUATIONS = "omi_flag_evaluations_total"
# Strict single-selector grammar for ramp.samples: only this flag's `omi_flag_evaluations_total` series
# (optional single range fn + optional single aggregation + optional `> N` threshold). No binary arithmetic,
# no `or`, and no second metric can appear.
SAMPLE_QUERY = re.compile(
    r"^\s*"
    r"(?:(?P<agg>sum|max|min|avg)\s*\(\s*)?"
    r"(?:(?P<fn>increase|rate|irate|delta|count_over_time)\s*\(\s*)?"
    r"omi_flag_evaluations_total\s*\{(?P<labels>[^}]+)\}"
    r"(?P<window>\s*\[\s*[1-9]\d*[smhd]\s*\])?"
    r"(?P<closes>(?:\s*\))*)"
    r"(?:\s*(?P<cmp_op>>=?)\s*(?P<cmp_val>[0-9]+(?:\.[0-9]+)?))?"
    r"\s*$"
)
LABEL_MATCHER = re.compile(r'^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"([^"]*)"\s*$')
INTENT_HELP = (
    "human intent: intent: cohort_feature|experiment|human_dark with approval_ref (event:ev-..., anx:..., "
    "a GitHub PR or issue URL, or R-YYYYMMDD-NN) and review_by or expires_at"
)
DEFAULT_OFF_HELP = (
    "default on as ops_kill (fail: open); or lifecycle: rollout with ramp.activation (auto_open_on_deploy, "
    f"or initial_percent >= 1), ramp.samples (PromQL on {FLAG_EVALUATIONS}{{flag='<key>'}}) "
    f"and ramp.done_by; or {INTENT_HELP}"
)
ACTION_ENV_ARG = re.compile(r"--(?:update|set)-env-vars(?:=|\s+)(?:\"([^\"]*)\"|'([^']*)'|([^\s\\]+))", re.S)
ACTION_ASSIGNMENT = re.compile(r"^\s*([A-Z][A-Z0-9_]+)=([^,\s]+)")


@dataclass(frozen=True)
class Read:
    key: str
    path: str
    line: int


@dataclass(frozen=True)
class Declaration(Read):
    platform: str
    workload: str
    environment: str
    source: str


def load_registry(path: Path) -> dict[str, list[dict[str, Any]]]:
    return _parse_yaml_subset(path)


def _ramp_applies_to(entry: dict[str, Any]) -> bool:
    return entry.get("lifecycle") == "rollout" and (
        entry.get("decision") in {"pending", "undecided"} or entry.get("terminal") == "undecided"
    )


def effective_due(entry: dict[str, Any]) -> date:
    """The review date, extended only by the row's single bounded extension."""
    due = date.fromisoformat(entry["review_by"])
    if "extension" in entry:
        due = max(due, date.fromisoformat(entry["extension"]["until"]))
    return due


def ramp_due(entry: dict[str, Any]) -> date:
    """Use the same extension for the ramp deadline and review deadline."""
    due = date.fromisoformat(entry["ramp"]["done_by"])
    if "extension" in entry:
        due = max(due, date.fromisoformat(entry["extension"]["until"]))
    return due


def due_dates(entry: dict[str, Any]) -> list[tuple[str, date]]:
    if entry.get("lifecycle") not in {"rollout", "experiment"}:
        return []
    deadlines = [("review", effective_due(entry))]
    if _ramp_applies_to(entry) and "ramp" in entry:
        deadlines.append(("ramp", ramp_due(entry)))
    return deadlines


def _validate_shadow(entry: dict[str, Any], label: str, errors: list[str]) -> None:
    shadow = entry.get("shadow")
    if shadow is None:
        try:
            created = date.fromisoformat(entry["created"])
        except (KeyError, TypeError, ValueError):
            return
        if (
            created >= SHADOW_REQUIRED_FROM
            and SHADOW_KEY.search(entry.get("key", ""))
            and entry.get("lifecycle") in {"rollout", "experiment"}
            and entry.get("decision") not in SETTLED_DECISIONS
        ):
            errors.append(
                f"{label}: shadow is required for new _MODE rollout rows created on or after "
                f"{SHADOW_REQUIRED_FROM.isoformat()}: {{readout_by, metric}}"
            )
        return
    if not isinstance(shadow, dict) or set(shadow) != {"readout_by", "metric"}:
        errors.append(f"{label}: shadow must be an object with exactly readout_by and metric")
        return
    if entry.get("lifecycle") not in {"rollout", "experiment"}:
        errors.append(f"{label}: shadow requires rollout or experiment lifecycle")
    if not SHADOW_KEY.search(entry.get("key", "")):
        errors.append(f"{label}: shadow is only for config.refactor_modes *_MODE families, which read the expiry table")
    if not isinstance(shadow["metric"], str) or not SHADOW_METRIC.match(shadow["metric"]):
        errors.append(f"{label}: shadow.metric must name the readout metric or log event")
    try:
        readout_by = date.fromisoformat(shadow["readout_by"])
        created = date.fromisoformat(entry["created"])
    except (KeyError, TypeError, ValueError):
        errors.append(f"{label}: shadow.readout_by must be an ISO date")
        return
    if entry.get("decision") not in SETTLED_DECISIONS and not 0 <= (readout_by - created).days <= EXPIRY_DAYS:
        errors.append(f"{label}: shadow.readout_by must be 0 to {EXPIRY_DAYS} days after created")


def expiry_deadline(entry: dict[str, Any]) -> date:
    default = date.fromisoformat(entry["created"]) + timedelta(days=EXPIRY_DAYS)
    ruling = EXPIRY_RULINGS.get(entry["key"])
    if not ruling:
        return default
    reference, reason, until = ruling
    if not (re.fullmatch(r"R-\d{8}-\d+", reference) and reason.strip() and default < until <= default + timedelta(days=14)):
        raise ValueError(f"{entry['key']}: require a reasoned ruling for at most 14 extra days")
    return until


def settlement_dates(registry: dict[str, Any]) -> dict[str, str]:
    """Open shadows and partial rollouts. Use partial: true for nonstandard cohort keys."""
    return {
        row["key"]: expiry_deadline(row).isoformat()
        for row in registry["flags"]
        if row.get("decision") not in SETTLED_DECISIONS
        and row.get("lifecycle") in {"rollout", "experiment"}
        and (
            row.get("shadow") or row.get("partial") or row.get("intent") == "cohort_feature"
            or row["key"] in LEGACY_SHADOW_KEYS
            or (_valid_initial_percent(percent := row.get("ramp", {}).get("initial_percent")) and percent < 100)
            or any(PARTIAL_KEY.search(key) for key in [row["key"], *row.get("aliases", [])])
        )
    }


def render_settlements(registry: dict[str, Any]) -> str:
    """Data-only mirror for the workspace lane gate. Never execute product code there."""
    return json.dumps(settlement_dates(registry), sort_keys=True, indent=2) + "\n"


def shadow_expiry(registry: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    """Every key and alias of a shadow row, mapped to the first date its shadow no longer runs."""
    table: dict[str, str] = {}
    for entry in registry.get("flags", []):
        shadow = entry.get("shadow")
        if not isinstance(shadow, dict) or "readout_by" not in shadow:
            continue
        expires = expiry_deadline(entry)
        for name in (entry["key"], *entry.get("aliases", [])):
            table[name] = expires.isoformat()
    return dict(sorted(table.items()))


def reliability_names(root: Path) -> frozenset[str]:
    """The experiment names config.reliability_experiments reads, and can therefore turn off."""
    path = root / RELIABILITY_EXPERIMENTS_PATH
    return frozenset(RELIABILITY_NAME.findall(path.read_text(encoding="utf-8"))) if path.is_file() else frozenset()


def _scored_experiment(entry: dict[str, Any], names: frozenset[str]) -> bool:
    """A backend-only reliability experiment created since the rule. Only a win lifts the end date: a killed
    one keeps it, or settling the row would turn it back on while its flag store rule is still active."""
    created = _iso_date(entry.get("created"))
    return (
        entry.get("key") in names
        and entry.get("lifecycle") == "experiment"
        and entry.get("surfaces") == ["backend"]
        and entry.get("decision") not in {"graduate", "ship"}
        and created is not None
        and created >= SCORED_EXPERIMENT_FROM
    )


def _validate_experiment(entry: dict[str, Any], label: str, names: frozenset[str], errors: list[str]) -> None:
    if not _scored_experiment(entry, names):
        return

    def positive(value: object, kinds: tuple[type, ...]) -> bool:
        return type(value) in kinds and 0 < value < float("inf")  # type: ignore[operator]

    def named(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    guardrails = entry.get("guardrails")
    checks = {
        "intent: experiment": entry.get("intent") == "experiment",
        "approval_ref": named(entry.get("approval_ref")),
        "prereg": named(entry.get("prereg")),
        "metric": named(entry.get("metric")),
        "min_effect (points, above 0)": positive(entry.get("min_effect"), (int, float)),
        "sample_per_arm (whole number, above 0)": positive(entry.get("sample_per_arm"), (int,)),
        "guardrails (a list of names)": isinstance(guardrails, list) and bool(guardrails) and all(map(named, guardrails)),
    }
    errors.extend(f"{label}: a reliability experiment needs {need}" for need, ok in checks.items() if not ok)
    created, expires = _iso_date(entry.get("created")), _iso_date(entry.get("expires_at"))
    if created is None or expires is None or not 0 < (expires - created).days <= EXPERIMENT_MAX_DAYS:
        errors.append(f"{label}: a reliability experiment needs expires_at 1 to {EXPERIMENT_MAX_DAYS} days after created")


def experiment_expiry(registry: dict[str, list[dict[str, Any]]], root: Path = ROOT) -> dict[str, str]:
    """Every scored experiment, mapped to the first UTC date it no longer runs."""
    names = reliability_names(root)
    return {
        entry["key"]: expires.isoformat()
        for entry in sorted(registry.get("flags", []), key=lambda row: row["key"])
        if _scored_experiment(entry, names) and (expires := _iso_date(entry.get("expires_at"))) is not None
    }


def _render_table(table: dict[str, str]) -> str:
    rows = "".join(f"    {key!r}: {value!r},\n" for key, value in table.items())
    return "{\n" + rows + "}" if rows else "{}"


def render_shadow_expiry(registry: dict[str, list[dict[str, Any]]], root: Path = ROOT) -> str:
    return (
        '"""Generated from config/feature-flags.yaml by scripts/render_shadow_expiry.py; do not edit.\n\n'
        "A shadow row stops by itself: from the date here, config.refactor_modes.mode() reads a\n"
        "``shadow`` binding as ``off`` (created + 7 days by default, R-20261222-04). A backend-only\n"
        "reliability experiment does too: from its date, config.reliability_experiments reads it as off for every account.\n"
        '"""\n\n'
        f"SHADOW_EXPIRES: dict[str, str] = {_render_table(shadow_expiry(registry))}\n\n"
        f"EXPERIMENT_EXPIRES: dict[str, str] = {_render_table(experiment_expiry(registry, root))}\n"
    )


def _validate_extension(entry: dict[str, Any], key: str, errors: list[str], as_of: date) -> None:
    if "extension" not in entry:
        return
    extension = entry["extension"]
    if not isinstance(extension, dict):
        errors.append(f"{key}: extension must be an object")
        return
    dates: dict[str, date] = {}
    for field in ("until", "granted"):
        try:
            dates[field] = date.fromisoformat(extension[field])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{key}: extension.{field} must be an ISO date")
    if len(dates) == 2 and not 0 <= (dates["until"] - dates["granted"]).days <= 14:
        errors.append(f"{key}: extension.until must be 0 to 14 days after extension.granted")
    if "granted" in dates and dates["granted"] > as_of:
        errors.append(f"{key}: extension.granted must not be in the future")
    reason = extension.get("reason")
    if (
        not isinstance(reason, str)
        or len(reason.strip()) < 15
        or reason.strip().casefold() in {"renew", "extend", "tbd", "later"}
    ):
        errors.append(f"{key}: extension.reason must be at least 15 characters and explain the delay")
    if not isinstance(extension.get("by"), str) or not extension["by"].strip():
        errors.append(f"{key}: extension.by must name the owning lane")


def _single_user_cohort_step(step: str) -> bool:
    normalized = step.strip().casefold().replace("_", " ")
    return bool(
        re.search(r"\b(?:single|one|1)[ -]?(?:user|person|uid)\b", normalized)
        or re.search(r"\buid\s*[:=]\s*[a-z0-9_-]+\b", normalized)
        or re.search(r"(?:^|\s)@[a-z0-9_.-]+$", normalized)
        or re.search(r"\b[a-z][a-z0-9.'-]*[- ]only$", normalized)
        or re.fullmatch(r"[a-z0-9.+-]+@[a-z0-9.-]+", normalized)
    )


def _valid_initial_percent(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 100


def _names(entry: dict[str, Any], key: str) -> tuple[str, ...]:
    aliases = entry.get("aliases")
    return (entry.get("key") or key, *(aliases if isinstance(aliases, list) else ()))


def _valid_samples(value: object, names: tuple[str, ...]) -> bool:
    """Strict single-selector PromQL whose label set is EXACTLY {flag="<key>", outcome="on"}
    (no extra matchers, no arithmetic/or/second metric, positive window, positive threshold)."""
    if not isinstance(value, str):
        return False
    match = SAMPLE_QUERY.fullmatch(value)
    if not match:
        return False
    opens = int(bool(match.group("agg"))) + int(bool(match.group("fn")))
    if match.group("closes").count(")") != opens or bool(match.group("fn")) != bool(match.group("window")):
        return False
    if match.group("cmp_op") == ">=" and float(match.group("cmp_val")) <= 0:
        return False
    parts = match.group("labels").split(",")
    if len(parts) != 2:
        return False
    pairs: dict[str, str] = {}
    for part in parts:
        lm = LABEL_MATCHER.fullmatch(part)
        if not lm or lm.group(1) in pairs:
            return False
        pairs[lm.group(1)] = lm.group(2)
    return pairs.get("outcome") == "on" and pairs.get("flag") in names


def _iso_date(value: object) -> date | None:
    try:
        return date.fromisoformat(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _extended(entry: dict[str, Any], key: str, due: date | None, as_of: date) -> date | None:
    """Apply the row's one extension to a deadline, but only when that extension is valid."""
    invalid: list[str] = []
    _validate_extension(entry, key, invalid, as_of)
    if due is None or invalid or "extension" not in entry:
        return due
    return max(due, date.fromisoformat(entry["extension"]["until"]))


def _intent_errors(entry: dict[str, Any], key: str, as_of: date, touched: bool) -> list[str]:
    """Typed human intent: who asked for this default-off path, where, and until when."""
    errors: list[str] = []
    intent = entry.get("intent")
    if intent not in INTENTS:
        errors.append(f"{key}: intent must be one of {', '.join(sorted(INTENTS))}")
    ref = entry.get("approval_ref")
    ref_text = ref.strip() if isinstance(ref, str) else ""
    ref_ok = isinstance(ref, str) and bool(APPROVAL_REF.fullmatch(ref_text))
    if "approval_ref" in entry and not ref_ok:
        errors.append(
            f"{key}: approval_ref must be event:ev-..., anx:..., a GitHub PR or issue URL, or (ruling:)R-YYYYMMDD-NN"
        )
    elif (
        touched
        and intent == "human_dark"
        and "approval_ref" in entry
        and not HUMAN_DARK_APPROVAL_REF.fullmatch(ref_text)
    ):
        errors.append(
            f"{key}: intent human_dark requires an individual approval_ref "
            "(event:ev-... or ruling:R-YYYYMMDD-NN / R-YYYYMMDD-NN), not a coarse card: or PR URL"
        )
    cohort = entry.get("cohort")
    if "cohort" in entry and (not isinstance(cohort, str) or not cohort.strip()):
        errors.append(f"{key}: cohort must be a nonempty targeting rule")
    cohort_ok = intent in COHORT_INTENTS and isinstance(cohort, str) and bool(cohort.strip())
    if intent in INTENTS and not ref_ok and not cohort_ok and "approval_ref" not in entry:
        need = "approval_ref or a cohort targeting rule" if intent in COHORT_INTENTS else "approval_ref"
        errors.append(f"{key}: intent {intent} requires {need} as verifiable human approval")
    expires_at = _iso_date(entry.get("expires_at"))
    if "expires_at" in entry and expires_at is None:
        errors.append(f"{key}: expires_at must be an ISO date")
    # check_diff_rules forbids moving review_by later, so the extension is its only way forward.
    # expires_at is a hard end that no extension moves.
    review_by = _extended(entry, key, _iso_date(entry.get("review_by")), as_of)
    parsed = [d for d in (review_by, expires_at) if d is not None]
    if not parsed:
        errors.append(f"{key}: intent requires review_by or expires_at")
    elif touched and min(parsed) < as_of:
        errors.append(f"{key}: intent review_by/expires_at {min(parsed)} is in the past; renew it or retire the flag")
    return errors


def _activation_errors(entry: dict[str, Any], key: str, as_of: date, touched: bool) -> list[str]:
    """An executable rollout: it opens by itself, and a query shows whether it served."""
    ramp = entry.get("ramp") if isinstance(entry.get("ramp"), dict) else {}
    missing = []
    if ramp.get("activation") not in ACTIVATIONS and not _valid_initial_percent(ramp.get("initial_percent")):
        missing.append("ramp.activation: auto_open_on_deploy or ramp.initial_percent >= 1")
    if not _valid_samples(ramp.get("samples"), _names(entry, key)):
        missing.append("ramp.samples (PromQL)")
    done_by = _iso_date(ramp.get("done_by"))
    if done_by is None:
        missing.append("ramp.done_by")
    if missing:
        return [
            f"{key}: fail: closed rollout outside {ADMISSION_BASELINE_PATH} lacks {', '.join(missing)}; "
            f"a prose ramp is not an activation. Use {DEFAULT_OFF_HELP}"
        ]
    done_by = _extended(entry, key, done_by, as_of)
    if touched and done_by is not None and done_by < as_of:
        return [f"{key}: ramp.done_by {done_by} is in the past; ramp or retire"]
    return []


def admission_errors(
    registry: dict[str, list[dict[str, Any]]],
    baseline: dict[str, Any],
    *,
    base_flags: dict[str, dict[str, Any]] | None,
    as_of: date,
) -> list[str]:
    """Rows outside the frozen admission baseline: canonical owner, and no default-off without proof.

    A row is touched when it is new or differs from the merge-base row (or there is no merge-base);
    only touched rows must carry a future date, so a lapsing date never turns every branch red.
    """
    errors: list[str] = []
    fail_closed: dict[str, str] = baseline["fail_closed"]
    owners: dict[str, str] = baseline["owners"]
    for entry in registry.get("flags", []):
        key = entry["key"]
        lifecycle = entry.get("lifecycle")
        touched = base_flags is None or base_flags.get(key) != entry
        owner = entry.get("owner")
        if owner not in CANONICAL_OWNERS and owners.get(key) != owner:
            errors.append(
                f"{key}: owner {owner!r} is not canonical; new and re-owned rows name one of "
                + ", ".join(sorted(CANONICAL_OWNERS))
            )
        has_intent = any(field in entry for field in ("intent", "approval_ref", "cohort", "expires_at"))
        if has_intent:
            errors.extend(_intent_errors(entry, key, as_of, touched))
        if entry.get("fail") != "closed" or fail_closed.get(key) == lifecycle:
            continue
        if lifecycle in {"config_switch", "ops_kill"}:
            errors.append(
                f"{key}: a new fail: closed {lifecycle} is refused (dark-code ruling, David 2026-12-18); "
                f"{DEFAULT_OFF_HELP}"
            )
        elif has_intent:
            continue
        elif lifecycle == "rollout":
            errors.extend(_activation_errors(entry, key, as_of, touched))
        else:
            errors.append(f"{key}: a new fail: closed {lifecycle} needs {INTENT_HELP}")
    return errors


def admission_snapshot(registry: dict[str, list[dict[str, Any]]], unregistered_reads: set[str]) -> dict[str, Any]:
    """What the admission baseline grandfathers for this registry and code: regenerate, then only shrink."""
    flags = registry.get("flags", [])
    return {
        "fail_closed": {entry["key"]: entry["lifecycle"] for entry in flags if entry.get("fail") == "closed"},
        "owners": {entry["key"]: entry["owner"] for entry in flags if entry.get("owner") not in CANONICAL_OWNERS},
        "unregistered_reads": sorted(unregistered_reads),
    }


def render_admission_baseline(baseline: dict[str, Any]) -> str:
    return json.dumps(baseline, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def parse_admission_baseline(content: str) -> dict[str, Any]:
    data = json.loads(content)
    if not isinstance(data, dict) or set(data) != set(ADMISSION_SECTIONS):
        raise ValueError(f"{ADMISSION_BASELINE_PATH}: expected exactly {', '.join(ADMISSION_SECTIONS)}")
    for section in ("fail_closed", "owners"):
        rows = data[section]
        if not isinstance(rows, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) or not v.strip() for k, v in rows.items()
        ):
            raise ValueError(f"{ADMISSION_BASELINE_PATH}: {section} must map flag keys to nonempty text")
    reads = data["unregistered_reads"]
    if not isinstance(reads, list) or any(not isinstance(k, str) for k in reads) or len(set(reads)) != len(reads):
        raise ValueError(f"{ADMISSION_BASELINE_PATH}: unregistered_reads must be a list of unique names")
    return data


def admission_baseline_errors(
    baseline: dict[str, Any],
    previous: dict[str, Any] | None,
    base_registry: dict[str, list[dict[str, Any]]] | None,
    registry: dict[str, list[dict[str, Any]]],
    *,
    present: set[str] | None,
    known: set[str],
    base_reads: set[str] | None = None,
) -> list[str]:
    """Shrink-only: never grows past the merge-base copy (or, when seeding, past the merge-base registry
    and the unregistered reads ``base_reads`` found in the merge-base tree, never this diff's own list),
    and drops each row once it no longer grandfathers anything."""
    errors: list[str] = []
    if previous is not None:
        allowed = previous
    elif base_registry is not None:
        allowed = admission_snapshot(base_registry, base_reads or set())
    else:
        allowed = None
    if allowed is not None:
        for section in ("fail_closed", "owners"):
            for key, value in baseline[section].items():
                if allowed[section].get(key) != value:
                    errors.append(f"{ADMISSION_BASELINE_PATH}: {section} growth is forbidden ({key})")
        for key in sorted(set(baseline["unregistered_reads"]) - set(allowed["unregistered_reads"])):
            errors.append(f"{ADMISSION_BASELINE_PATH}: unregistered_reads growth is forbidden ({key})")
    flags = {entry["key"]: entry for entry in registry.get("flags", [])}
    for key, lifecycle in baseline["fail_closed"].items():
        entry = flags.get(key)
        if entry is None or entry.get("fail") != "closed" or entry.get("lifecycle") != lifecycle:
            errors.append(f"{ADMISSION_BASELINE_PATH}: fail_closed {key} no longer matches the registry; delete it")
    for key, owner in baseline["owners"].items():
        entry = flags.get(key)
        if entry is None or entry.get("owner") != owner or owner in CANONICAL_OWNERS:
            errors.append(f"{ADMISSION_BASELINE_PATH}: owners {key} no longer matches the registry; delete it")
    if present is not None:
        for key in baseline["unregistered_reads"]:
            if key in known or key not in present:
                errors.append(f"{ADMISSION_BASELINE_PATH}: unregistered_reads {key} is registered or unread; delete it")
    return errors


def _validate_ramp(entry: dict[str, Any], label: str, errors: list[str]) -> None:
    if "ramp" not in entry:
        return
    ramp = entry["ramp"]
    if not isinstance(ramp, dict):
        errors.append(f"{label}: ramp must be an object")
        return
    cohorts = ramp.get("cohorts")
    if (
        not isinstance(cohorts, list)
        or not cohorts
        or any(not isinstance(step, str) or not step.strip() for step in cohorts)
    ):
        errors.append(f"{label}: ramp.cohorts must be a nonempty list of nonempty strings")
    elif _single_user_cohort_step(cohorts[-1]):
        errors.append(f"{label}: ramp.cohorts terminal step must not be single-user (David-only is never terminal)")
    for field in ("clean_metric", "expander"):
        if not isinstance(ramp.get(field), str) or not ramp[field].strip():
            errors.append(f"{label}: ramp.{field} is required")
    if "activation" in ramp and ramp["activation"] not in ACTIVATIONS:
        errors.append(f"{label}: ramp.activation must be one of {', '.join(sorted(ACTIVATIONS))}")
    if "initial_percent" in ramp and not _valid_initial_percent(ramp["initial_percent"]):
        errors.append(f"{label}: ramp.initial_percent must be a number from 1 to 100")
    if "samples" in ramp and not _valid_samples(ramp["samples"], _names(entry, label)):
        errors.append(
            f"{label}: ramp.samples must be a PromQL query that reads the activated path: "
            f'{FLAG_EVALUATIONS}{{flag="<key>"}} (unrelated or generic metrics are refused)'
        )
    try:
        done_by = date.fromisoformat(ramp["done_by"])
    except (KeyError, TypeError, ValueError):
        errors.append(f"{label}: ramp.done_by must be an ISO date")
    else:
        try:
            review_by = date.fromisoformat(entry["review_by"])
        except (KeyError, TypeError, ValueError):
            return
        if done_by > review_by:
            errors.append(f"{label}: ramp.done_by must be on or before review_by")


def validate_registry(
    registry: dict[str, list[dict[str, Any]]], *, root: Path = ROOT, as_of: date | None = None
) -> list[str]:
    errors: list[str] = []
    current_date = as_of or datetime.now(timezone.utc).date()
    default_off_ops: set[str] = set()
    names: dict[str, str] = {}
    resolved_root = root.resolve()
    experiment_names = reliability_names(resolved_root)
    if set(registry) != {"flags", "ignore", "retired"}:
        errors.append("registry must contain exactly flags:, ignore:, and retired: sections")
    for section in ("flags", "ignore", "retired"):
        for index, entry in enumerate(registry.get(section, []), 1):
            label = f"{section}[{index}]"
            key = entry.get("key")
            if not isinstance(key, str) or not key.strip():
                errors.append(f"{label}: key must be nonempty")
                continue
            keys = [key]
            if section == "flags":
                aliases = entry.get("aliases", [])
                if not isinstance(aliases, list) or not all(isinstance(alias, str) and alias for alias in aliases):
                    errors.append(f"{label}: aliases must be a list of nonempty names")
                    aliases = []
                keys += aliases
                for field, allowed in (
                    ("kind", KINDS),
                    ("lifecycle", LIFECYCLES),
                    ("fail", FAILS),
                    ("decision", DECISIONS),
                ):
                    if entry.get(field) not in allowed:
                        errors.append(f"{label}: invalid {field}: {entry.get(field)!r}")
                lifecycle = entry.get("lifecycle")
                decision = entry.get("decision")
                terminal = entry.get("terminal")
                if "terminal" not in entry:
                    errors.append(f"{label}: terminal is required")
                elif terminal not in TERMINALS:
                    errors.append(f"{label}: invalid terminal: {terminal!r}")
                if lifecycle in {"ops_kill", "config_switch"} and terminal != "keep":
                    errors.append(f"{label}: {lifecycle} terminal must be keep")
                if lifecycle in {"rollout", "experiment"} and entry.get("owner") == "unowned":
                    errors.append(f"{label}: {lifecycle} owner must not be unowned")
                terminal_for_decision = {
                    "graduate": "on",
                    "ship": "on",
                    "kill": "off",
                    "keep": "keep",
                    "with_legacy": "off",
                }
                if decision in terminal_for_decision and terminal != terminal_for_decision[decision]:
                    errors.append(f"{label}: decision {decision} requires terminal {terminal_for_decision[decision]}")
                if decision == "kill_after_readout" and (lifecycle != "experiment" or terminal != "undecided"):
                    errors.append(f"{label}: kill_after_readout requires experiment lifecycle and undecided terminal")
                surfaces = entry.get("surfaces")
                if not isinstance(surfaces, list) or not surfaces or any(s not in SURFACES for s in surfaces):
                    errors.append(f"{label}: invalid surfaces")
                for field in ("summary", "owner", "created"):
                    if not isinstance(entry.get(field), str) or not entry[field].strip():
                        errors.append(f"{label}: {field} is required")
                for field in ("created", "review_by"):
                    if field in entry:
                        try:
                            date.fromisoformat(entry[field])
                        except (TypeError, ValueError):
                            errors.append(f"{label}: {field} must be an ISO date")
                _validate_ramp(entry, label, errors)
                if "partial" in entry and entry["partial"] is not True:
                    errors.append(f"{label}: partial must be true when present")
                _validate_shadow(entry, label, errors)
                _validate_experiment(entry, label, experiment_names, errors)
                _validate_extension(entry, key, errors, current_date)
                if lifecycle == "ops_kill" and entry.get("fail") == "closed":
                    default_off_ops.add(key)
                    if key not in OPS_KILL_DEFAULT_OFF_ALLOWLIST:
                        errors.append(f"{key}: ops_kill must default on (fail: open; off is the kill); {DEFAULT_OFF_HELP}")
                if _ramp_applies_to(entry) and "ramp" not in entry:
                    try:
                        created = date.fromisoformat(entry["created"])
                    except (KeyError, TypeError, ValueError):
                        pass
                    else:
                        if created >= RAMP_REQUIRED_FROM:
                            errors.append(
                                f"{label}: ramp is required for pending/undecided rollout rows created on or after "
                                f"{RAMP_REQUIRED_FROM.isoformat()}"
                            )
                if entry.get("lifecycle") in {"experiment", "rollout"} and "review_by" not in entry:
                    errors.append(f"{label}: review_by is required for experiment/rollout")
                if entry.get("lifecycle") in {"ops_kill", "config_switch"} and "review_by" in entry:
                    errors.append(f"{label}: ops_kill/config_switch must omit review_by")
                prereg = entry.get("prereg")
                if isinstance(prereg, str) and prereg.strip():
                    candidate = Path(prereg)
                    resolved = (resolved_root / candidate).resolve()
                    if candidate.is_absolute():
                        errors.append(f"{label}: prereg must be a repo-relative path: {prereg}")
                    elif not resolved.is_relative_to(resolved_root):
                        errors.append(f"{label}: prereg escapes the repository root: {prereg}")
                    elif not resolved.is_file():
                        # Cone-mode sparse checkouts do not materialise
                        # out-of-cone paths, so a prereg doc that is real at
                        # HEAD is valid evidence; absent from disk AND HEAD is
                        # still an error. None means "not a git repo" (tests
                        # validate against plain directories): disk only.
                        tracked = head_tree_paths(resolved_root)
                        relative = resolved.relative_to(resolved_root).as_posix()
                        if tracked is None or relative not in tracked:
                            errors.append(f"{label}: prereg file does not exist: {prereg}")
                elif "prereg" in entry:
                    errors.append(f"{label}: prereg must be a nonempty repo-relative path")
                elif entry.get("lifecycle") == "experiment" and entry.get("decision") in {"pending", "undecided", "kill_after_readout"}:
                    errors.append(f"{label}: prereg is required for experiments")
                ph = entry.get("posthog")
                if entry.get("kind") == "posthog":
                    if (
                        not isinstance(ph, dict)
                        or ph.get("row") not in {"expected", "absent"}
                        or ph.get("role") not in POSTHOG_ROLES
                    ):
                        errors.append(
                            f"{label}: posthog requires row expected|absent and role enable|kill|exposure|payload|readout"
                        )
                    elif ph.get("role") == "readout" and (
                        ph.get("row") != "expected" or entry.get("lifecycle") != "experiment"
                    ):
                        errors.append(f"{label}: posthog role readout requires lifecycle experiment and row expected")
                elif ph is not None:
                    errors.append(f"{label}: posthog block requires kind: posthog")
                if "pairs_with" in entry and (
                    not isinstance(entry["pairs_with"], list)
                    or not all(isinstance(p, str) for p in entry["pairs_with"])
                ):
                    errors.append(f"{label}: pairs_with must be a list of names")
            elif section == "ignore":
                if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
                    errors.append(f"{label}: ignore requires reason")
            else:
                kind = entry.get("kind")
                if kind == "posthog":
                    if entry.get("posthog") != {"row": "delete"}:
                        errors.append(f"{label}: retired posthog rows require posthog row: delete")
                elif kind in {"hardcoded", "env", "server_capability"}:
                    if "posthog" in entry:
                        errors.append(f"{label}: retired hardcoded/env entries must omit posthog")
                else:
                    errors.append(f"{label}: retired requires kind: posthog, hardcoded, or env")
                if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
                    errors.append(f"{label}: retired requires reason")
                try:
                    date.fromisoformat(entry["retired"])
                except (KeyError, TypeError, ValueError):
                    errors.append(f"{label}: retired must be an ISO date")
            for name in keys:
                if name in names:
                    errors.append(f"duplicate key or alias: {name} ({names[name]}, {label})")
                names[name] = label
    if resolved_root == ROOT.resolve():
        stale = sorted(OPS_KILL_DEFAULT_OFF_ALLOWLIST - default_off_ops)
        if stale:
            errors.append("remove stale ops_kill default-off allowlist entries: " + ", ".join(stale))
    return errors


def tracked_code_paths(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root,
        stdout=subprocess.PIPE,
        check=True,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    )
    return sorted({p.decode("utf-8") for p in result.stdout.split(b"\0") if p})


def source_text(root: Path, path: str) -> str | None:
    """File content from the working tree, falling back to the HEAD blob.

    Cone-mode sparse checkouts keep out-of-cone paths in the index but do not
    materialise them, so flag reads outside the cone must be scanned at HEAD
    or the registry misreports those flags as stale. None = unreadable
    everywhere (deleted without a commit): callers skip, as before.
    """
    file = root / path
    if file.is_file():
        return file.read_text(encoding="utf-8")
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"HEAD:{path}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    )
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8")


def relevant_code(path: str) -> bool:
    if path.startswith("backend/") and path.endswith(".py"):
        return not any(part in path.split("/") for part in ("tests", "testing", "scripts", "migrations", ".venv"))
    if path.startswith("llm_gateway/") and path.endswith(".py"):
        return "/tests/" not in path
    if path.startswith("backend-go/") and path.endswith(".go"):
        return not path.endswith("_test.go") and not any(
            part in path.split("/") for part in ("testdata", "vendor", "parity")
        )
    if path.startswith("app/lib/") and path.endswith(".dart"):
        return not path.endswith(DART_GENERATED) and "/l10n/" not in path and "/generated/" not in path
    return (
        path.startswith("desktop/macos/Desktop/Sources/")
        and path.endswith(".swift")
        and "/Generated/" not in path
        or path.startswith(("web/", "desktop/windows/src/"))
        and path.endswith((".ts", ".tsx"))
        and "/generated/" not in path.lower()
    )


def python_reads(path: str, text: str, known: set[str], *, scan_all: bool = False) -> list[tuple[str, int]]:
    # scan_all skips the cheap token gate; added_read_keys uses it for the base side of a diff so a
    # file that gains a token does not report its unchanged reads as added.
    if not scan_all and not any(
        token in text
        for token in ("getenv", "environ", "_FLAG_KEY", "_ENV", "_COHORT", "_HEADER", "enabled_env_var", "kill_switch", "default_on", "default_off")
    ):
        return []
    tree = ast.parse(text, filename=path)
    values: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                for target in targets:
                    if isinstance(target, ast.Name):
                        values[target.id] = value.value
    found: list[tuple[str, int]] = []

    def literal(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return values.get(node.id)
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if node.args and isinstance(func, ast.Attribute):
                if func.attr == "getenv" and isinstance(func.value, ast.Name) and func.value.id == "os":
                    key = literal(node.args[0])
                    if key and (FLAG_SUFFIX.search(key) or key in known):
                        found.append((key, node.lineno))
                elif (
                    func.attr == "get"
                    and isinstance(func.value, ast.Attribute)
                    and isinstance(func.value.value, ast.Name)
                    and func.value.value.id == "os"
                    and func.value.attr == "environ"
                ):
                    key = literal(node.args[0])
                    if key and (FLAG_SUFFIX.search(key) or key in known):
                        found.append((key, node.lineno))
                elif func.attr in {"get_feature_flag", "feature_enabled", "is_feature_enabled"}:
                    key = literal(node.args[0])
                    if key:
                        found.append((key, node.lineno))
            if isinstance(func, ast.Name) and func.id == "cohort_admits" and node.args:
                cohort = literal(node.args[0])
                if cohort and f"{cohort}_COHORT" in known:
                    found.append((f"{cohort}_COHORT", node.lineno))
            for arg in (*node.args, *(keyword.value for keyword in node.keywords)):
                key = literal(arg)
                if key and (key in known or (FLAG_SUFFIX.search(key) and re.fullmatch(r"[A-Z][A-Z0-9_]+", key))):
                    found.append((key, node.lineno))
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "os"
            and node.value.attr == "environ"
        ):
            key = literal(node.slice)
            if key and (FLAG_SUFFIX.search(key) or key in known):
                found.append((key, node.lineno))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id.endswith("_FLAG_KEY") for target in targets):
                key = literal(node.value)
                if key:
                    found.append((key, node.lineno))
            for target in targets:
                if isinstance(target, ast.Name) and target.id in known and target.id in {"ACCOUNT_CUTOVER_COHORT"}:
                    found.append((target.id, node.lineno))
                if isinstance(target, ast.Name) and target.id in known and target.id.endswith("_COHORT"):
                    found.append((target.id, node.lineno))
                if (
                    isinstance(target, ast.Name)
                    and (target.id.endswith(("_ENV", "_HEADER")) or target.id == "enabled_env_var")
                    and literal(node.value) in known
                ):
                    found.append((literal(node.value), node.lineno))
    return found


def _in_client_comment(text: str, pos: int) -> bool:
    line_prefix = text[text.rfind("\n", 0, pos) + 1 : pos]
    return bool(re.search(r"(?:^|\s)//", line_prefix)) or text.rfind("/*", 0, pos) > text.rfind("*/", 0, pos)


def extract_code_reads(root: Path, known: set[str]) -> list[Read]:
    reads: list[Read] = []
    for path in tracked_code_paths(root):
        if not relevant_code(path):
            continue
        text = source_text(root, path)
        if text is None:
            continue
        reads.extend(extract_file_reads(path, text, known))
    return reads


def lever_reads(text: str) -> list[tuple[str, int]]:
    """Every lever named in KNOWN_LEVERS or DEFAULT_PERCENTAGES, as FIRESTORE_READ_LEVERS.<lever>."""
    found: list[tuple[str, int]] = []
    for node in ast.walk(ast.parse(text, filename=LEVERS_PATH)):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id in LEVER_TABLES for target in targets):
            continue
        for item in ast.walk(node.value):
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                found.append((f"{LEVERS_ENV}.{item.value}", item.lineno))
    return found


def extract_file_reads(path: str, text: str, known: set[str], *, scan_all: bool = False) -> list[Read]:
    matches: list[tuple[str, int]] = []
    if path.endswith(".py"):
        matches = python_reads(path, text, known, scan_all=scan_all)
        if path == LEVERS_PATH:
            matches += lever_reads(text)
    else:
        patterns = (
            (SWIFT_FLAG, SWIFT_LITERAL, SWIFT_HEADER, SWIFT_RUNTIME_ENV)
            if path.endswith(".swift")
            else (
                (DART_DEFINITION, DART_MASTER, DART_FLAG_READ, DART_ENV_READ)
                if path.endswith(".dart")
                else (GO_ENV_READ, GO_ENV_CONST)
                if path.endswith(".go")
                else (BUILD_DEFINE, TS_POSTHOG_FLAG, NODE_RUNTIME_ENV)
            )
        )
        for pattern in patterns:
            for match in pattern.finditer(text):
                if _in_client_comment(text, match.start()):
                    continue
                if pattern is GO_ENV_CONST:
                    const_name, key = match[1], match[2]
                    if not (
                        GO_LOOKUP_CALL.search(text)
                        and len(re.findall(r"\b" + re.escape(const_name) + r"\b", text)) >= 2
                    ):
                        continue
                elif pattern is GO_ENV_READ:
                    key = match[1] or match[2]
                else:
                    key = (
                        ("VITE_ENABLE_" if "import.meta.env.VITE_ENABLE_" in match.group(0) else "NEXT_PUBLIC_ENABLE_")
                        + match[1]
                        if pattern is BUILD_DEFINE
                        else match[1]
                    )
                # Only cataloged runtime environment reads are flag paths here.
                if pattern in (NODE_RUNTIME_ENV, SWIFT_RUNTIME_ENV) and key not in known:
                    continue
                if pattern in (GO_ENV_READ, GO_ENV_CONST, DART_ENV_READ) and key not in known and not CLIENT_FLAG_SUFFIX.search(key):
                    continue
                if not key.startswith("--"):
                    matches.append((key, text.count("\n", 0, match.start()) + 1))
        if path.endswith(".swift"):
            constants: dict[str, list[tuple[str, int]]] = {}
            for match in SWIFT_STRING_CONSTANT.finditer(text):
                if not _in_client_comment(text, match.start()):
                    constants.setdefault(match[1], []).append((match[2], match.start()))
            for match in SWIFT_POSTHOG_CONSTANT_READ.finditer(text):
                definitions = constants.get(match[1], [])
                if not _in_client_comment(text, match.start()) and len(definitions) == 1:
                    key, _ = definitions[0]
                    matches.append((key, text.count("\n", 0, match.start()) + 1))
        if path.endswith("ContextBucketsFeature.swift"):
            for match in SWIFT_HARDCODED.finditer(text):
                if _in_client_comment(text, match.start()):
                    continue
                key = "ContextBucketsFeature.isEnabled" if match[1] == "isEnabled" else match[1]
                if key in known:
                    matches.append((key, text.count("\n", 0, match.start()) + 1))
        if path.endswith(".go"):
            for match in GO_STORE_FLAG.finditer(text):
                if re.search(r"\bFlagEnabled\([^\n]*\b" + match[1] + r"\)", text):
                    matches.append((match[2], text.count("\n", 0, match.start()) + 1))
    return [Read(key, path, line) for key, line in matches]


def _manifest_workload(parents: tuple[str, ...]) -> tuple[str, str] | None:
    # Keep runtime identity: Cloud Run and a GKE pod are different workloads.
    if parents[:1] == ("gke",) and len(parents) == 3 and parents[-1] == "env":
        return "gke", parents[1]
    if parents == ("desktop_backend", "env"):
        return "desktop", "desktop_backend"
    if len(parents) == 4 and parents[0] == "cloud_run" and parents[1] in {"services", "jobs"} and parents[-1] == "env":
        platform = "cloud_run_service" if parents[1] == "services" else "cloud_run_job"
        return platform, "/".join(parents[:3])
    return None


def _require_yaml() -> None:
    if yaml is None:
        raise ModuleNotFoundError("PyYAML is required to read deploy declarations (pip install pyyaml)")


def _yaml_mappings(node, parents=(), ancestors=()):
    """Walk aliases at each use site, preserving the env path through mapping merges."""
    if not isinstance(node, (yaml.MappingNode, yaml.SequenceNode)):
        return
    if id(node) in ancestors:
        raise ValueError("recursive YAML declaration mapping")
    ancestors = (*ancestors, id(node))
    if isinstance(node, yaml.MappingNode):
        yield node, parents
        for key, value in node.value:
            if key.value == "<<":
                yield from _yaml_mappings(value, parents, ancestors)
            else:
                yield from _yaml_mappings(value, (*parents, key.value), ancestors)
    else:
        for value in node.value:
            yield from _yaml_mappings(value, parents, ancestors)


def _validated_chart_bindings(root: Path) -> dict[tuple[str, str], list[str]]:
    """Chart path/environment -> GKE sections whose expected env is validated against it.

    Mirror the composer's precedence for values_file: a per-env override wins
    over the shared section. Equality remains enforced by _validate_gke; this
    checker identifies sources and never substitutes for that admission check.
    """
    _require_yaml()
    sections: dict[str, dict[str, Any]] = {}
    for name, section in (
        ("_base.yaml", "environment_shared"),
        ("dev.overlay.yaml", "overlay"),
        ("prod.overlay.yaml", "overlay"),
    ):
        path = f"backend/deploy/runtime_env/{name}"
        text = source_text(root, path)
        try:
            document = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if text else {}
        except yaml.YAMLError as error:
            raise ValueError(f"{path}: invalid declaration YAML: {error}") from error
        sections[name] = ((document or {}).get(section) or {}).get("gke") or {}
    shared = sections["_base.yaml"]
    bindings: dict[tuple[str, str], list[str]] = {}
    for env in ("dev", "prod"):
        overlay = sections[f"{env}.overlay.yaml"]
        for workload in sorted(set(shared) | set(overlay)):
            base_service = shared.get(workload) or {}
            env_service = overlay.get(workload) or {}
            values_file = env_service.get("values_file", base_service.get("values_file"))
            if not isinstance(values_file, str) or not values_file:
                continue
            resolved = (root / values_file.replace("{env}", env)).resolve()
            try:
                path = resolved.relative_to(root.resolve()).as_posix()
            except ValueError as error:
                raise ValueError(f"gke/{workload}: values_file must be inside the repository") from error
            bindings.setdefault((path, env), []).append(workload)
    return bindings


def extract_deploy_declarations(root: Path) -> list[Declaration]:
    _require_yaml()
    files = [
        root / "backend/deploy/runtime_env" / name for name in ("_base.yaml", "dev.overlay.yaml", "prod.overlay.yaml")
    ]
    # Track the index so sparse checkouts still see unmaterialised chart files.
    files += [
        root / path
        for path in tracked_code_paths(root)
        if path.startswith("backend/charts/")
        and path.endswith("values.yaml")
        and Path(path).name.startswith(("dev_", "prod_"))
    ]
    bindings = _validated_chart_bindings(root)
    # A referenced chart need not use the conventional dev_/prod_ filename.
    files += [root / path for path, _ in bindings]
    files = list(dict.fromkeys(files))
    reads: list[Declaration] = []
    for file in files:
        path = file.relative_to(root).as_posix()
        text = source_text(root, path)
        if text is None:
            continue
        chart = "/charts/" in path or any(bound_path == path for bound_path, _ in bindings)
        if not chart:
            environments = ("dev", "prod") if file.name == "_base.yaml" else (file.name.split(".")[0],)
        elif file.name.startswith(("dev_", "prod_")):
            environments = (file.name.split("_")[0],)
        else:
            environments = tuple(sorted(env for bound_path, env in bindings if bound_path == path))
        try:
            tree = yaml.compose(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        except yaml.YAMLError as error:
            raise ValueError(f"{path}: invalid declaration YAML: {error}") from error
        fields = {key.value: value for key, value in tree.value} if isinstance(tree, yaml.MappingNode) else {}
        # Independent releases may share a chart (e.g. CPU LID).
        release = fields.get("fullnameOverride")
        release_name = release.value if isinstance(release, yaml.ScalarNode) else ""
        workload = re.sub(r"^(?:dev|prod)-omi-", "", release_name) or file.parent.name
        for node, parents in _yaml_mappings(tree):
            if chart:
                fields = {key.value: value for key, value in node.value}
                key_node = fields.get("name")
                candidates = [key_node] if isinstance(key_node, yaml.ScalarNode) else []
                platform = "gke"
                source = path
            else:
                section = parents[1:] if parents[:1] in {("environment_shared",), ("overlay",)} else parents
                identity = _manifest_workload(section)
                if identity is None:
                    continue
                platform, workload = identity
                source = f"backend/deploy/runtime_env#{workload}"
                candidates = [key for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
            for key_node in candidates:
                key = key_node.value
                if re.fullmatch(r"[A-Z][A-Z0-9_]+", key) and (FLAG_SUFFIX.search(key) or "ALLOWLIST" in key):
                    for env in environments:
                        # The referenced chart and expected GKE env are one source.
                        # Unreferenced charts retain their own source file identity.
                        owners = bindings.get((path, env), []) if chart else []
                        if owners:
                            reads.extend(
                                Declaration(
                                    key,
                                    path,
                                    key_node.start_mark.line + 1,
                                    "gke",
                                    owner,
                                    env,
                                    f"backend/deploy/runtime_env#{owner}",
                                )
                                for owner in owners
                            )
                        else:
                            reads.append(
                                Declaration(key, path, key_node.start_mark.line + 1, platform, workload, env, source)
                            )
    return reads


def _action_targets(path: str, text: str, start: int) -> tuple[str, str, tuple[str, ...]]:
    # Follow shell continuations in both directions, including flags after the env payload.
    begin = text.rfind("\n", 0, start) + 1
    while begin > 0 and text[:begin].rstrip("\n").endswith("\\"):
        begin = text.rfind("\n", 0, begin - 1) + 1
    end = text.find("\n", start)
    while end >= 0 and text[:end].endswith("\\"):
        end = text.find("\n", end + 1)
    command = text[begin : end if end >= 0 else len(text)].replace("\\\n", " ")
    targets = list(
        re.finditer(
            r"gcloud\s+run\s+(?:services\s+(?:update|replace)|deploy|jobs\s+(?:update|deploy))\s+[\"']?([a-z][a-z0-9-]*)",
            command[: start - begin],
        )
    )
    target = targets[-1] if targets else None
    if target is None:
        raise ValueError(f"{path}: cannot resolve workload for flag declaration; use the runtime manifest or chart")
    name = target[1]
    kind = "jobs" if "jobs" in target[0].split() else "services"
    platform = "cloud_run_job" if kind == "jobs" else "cloud_run_service"
    workload = f"cloud_run/{kind}/{name}"
    if re.search(r"--project(?:=|\s+)[\"']?based-hardware(?:[\"'\s]|$)", command):
        environments = ("prod",)
    elif re.search(r"--project(?:=|\s+)[\"']?based-hardware-dev(?:[\"'\s]|$)", command):
        environments = ("dev",)
    elif "prod" in Path(path).name:
        environments = ("prod",)
    else:
        # Shared actions and dispatch-selected environments can deploy to either environment.
        environments = ("dev", "prod")
    return platform, workload, environments


def extract_action_declarations(root: Path) -> list[Declaration]:
    """Find ramp/allowlist literals paired with their deployed workload and environment."""
    files = list((root / ".github/actions").rglob("action.yml"))
    files.extend((root / ".github/workflows").glob("*prod*.y*ml"))
    reads: list[Declaration] = []
    for file in files:
        if not file.is_file():
            continue
        path = file.relative_to(root).as_posix()
        text = file.read_text(encoding="utf-8")
        for match in ACTION_ENV_ARG.finditer(text):
            payload = next((value for value in match.groups() if value is not None), "")
            line = text.count("\n", 0, match.start()) + 1
            for item in payload.replace("\\\n", "").split(","):
                key, separator, _ = item.partition("=")
                key = key.strip()
                if separator and ("PERCENT" in key or "ALLOWLIST" in key):
                    platform, workload, environments = _action_targets(path, text, match.start())
                    reads.extend(Declaration(key, path, line, platform, workload, env, path) for env in environments)
        if path == ".github/actions/sync-backfill-lifecycle/action.yml":
            in_output = False
            for lineno, raw in enumerate(text.splitlines(), 1):
                if 'echo "sync_backfill_env_vars<<EOF"' in raw:
                    in_output = True
                    continue
                if in_output and 'echo "EOF"' in raw:
                    break
                if in_output:
                    assignment = ACTION_ASSIGNMENT.match(raw.strip().removeprefix('echo "').removesuffix('"'))
                    if assignment and ("PERCENT" in assignment[1] or "ALLOWLIST" in assignment[1]):
                        reads.extend(
                            Declaration(
                                assignment[1],
                                path,
                                lineno,
                                "cloud_run_service",
                                "cloud_run/services/backend-sync-backfill",
                                env,
                                path,
                            )
                            for env in ("dev", "prod")
                        )
    return reads


def duplicate_declaration_sources(declarations: list[Declaration]) -> dict[tuple[str, str, str, str], list[str]]:
    """Reject independent sources; overlays and values_file-validated pairs compose."""
    sources: dict[tuple[str, str, str, str], set[str]] = {}
    for declaration in declarations:
        if "PERCENT" in declaration.key or "ALLOWLIST" in declaration.key:
            identity = (declaration.key, declaration.platform, declaration.workload, declaration.environment)
            sources.setdefault(identity, set()).add(declaration.source)
    return {identity: sorted(paths) for identity, paths in sorted(sources.items()) if len(paths) > 1}


def overdue(registry: dict[str, list[dict[str, Any]]], as_of: date) -> list[str]:
    return sorted(
        entry["key"]
        for entry in registry.get("flags", [])
        if entry.get("lifecycle") in {"rollout", "experiment"}
        and entry.get("review_by")
        and effective_due(entry) < as_of
    )


def overdue_beyond_grace(registry: dict[str, list[dict[str, Any]]], as_of: date) -> list[str]:
    """Return rollout/experiment rows whose review date plus the grace has passed."""
    return sorted(
        entry["key"]
        for entry in registry.get("flags", [])
        if entry.get("lifecycle") in {"rollout", "experiment"}
        and entry.get("review_by")
        and effective_due(entry) + timedelta(days=REVIEW_GRACE_DAYS) < as_of
    )

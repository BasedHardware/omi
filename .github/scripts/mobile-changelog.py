#!/usr/bin/env python3
"""Manage mobile changelog fragments, release files, and store submission notes."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "app"
CHANGELOG_DIR = APP_DIR / "changelog"
UNRELEASED_DIR = CHANGELOG_DIR / "unreleased"
RELEASES_DIR = CHANGELOG_DIR / "releases"
NONE_KIND = "none"
EMPTY_RELEASE_NOTES = "Bug fixes and improvements"
IOS_NOTES_LIMIT = 4000
ANDROID_NOTES_LIMIT = 500
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STORES = ("ios", "android")

# A store's notes must never name the OTHER platform. Apple rejects
# cross-platform release notes under Guideline 2.3.10 (Accurate Metadata —
# 1.0.555 build 1336 was rejected 2026-10-06 for two Android bullets in the
# iOS What's New), and Play users should not be advertised iOS-only features.
# Keyed by the store whose notes are being checked; each pattern matches the
# OTHER platform's names. Case-insensitive whole-word matching so words that
# merely contain the letter sequence never trip the guard.
OTHER_PLATFORM_MENTION_RE = {
    "android": re.compile(r"\bios\b|\biphone\b|\bipad\b|\bipados\b|\bapple\b", re.IGNORECASE),
    "ios": re.compile(r"\bandroid\b|\bgoogle\s+play\b|\bplay\s+store\b", re.IGNORECASE),
}
# Backwards-compatible alias for the historical name.
CROSS_PLATFORM_MENTION_RE = OTHER_PLATFORM_MENTION_RE


class ChangelogError(ValueError):
    pass


def require_version(version: object) -> str:
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ChangelogError("version must be a strict major.minor.patch version")
    return version


def require_date(value: object) -> str:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise ChangelogError("date must be YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ChangelogError("date must be a real YYYY-MM-DD calendar date") from exc
    return value


def read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ChangelogError(f"{path} is not valid JSON: {exc}") from exc


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def is_none_kind_fragment(data: object) -> bool:
    return isinstance(data, dict) and data.get("kind") == NONE_KIND


def validate_entry(entry: object, source: str) -> dict[str, object] | str:
    """Validate one changes entry; return it verbatim when well-formed.

    An entry is either a plain string (ships to every store) or an object with
    a non-empty "change" plus an optional "platforms" list restricting it to a
    non-empty subset of the stores ("ios", "android"). Objects are returned
    verbatim so collect() never destroys platform tags on re-collection.
    """
    if isinstance(entry, str):
        if not entry.strip():
            raise ChangelogError(f"{source} must contain a non-empty 'change' string")
        return entry
    if isinstance(entry, dict):
        change = entry.get("change")
        if not isinstance(change, str) or not change.strip():
            raise ChangelogError(f"{source} object entries must contain a non-empty 'change' string")
        platforms = entry.get("platforms")
        if platforms is None:
            if set(entry) - {"change"}:
                raise ChangelogError(f"{source} object entries accept only 'change' and 'platforms'")
            return change
        if (
            not isinstance(platforms, list)
            or not platforms
            or any(not isinstance(store, str) or store not in STORES for store in platforms)
        ):
            raise ChangelogError(f"{source} entry platforms must be a non-empty subset of: {', '.join(STORES)}")
        if set(entry) - {"change", "platforms"}:
            raise ChangelogError(f"{source} object entries accept only 'change' and 'platforms'")
        return {"change": change, "platforms": [str(store) for store in platforms]}
    raise ChangelogError(f"{source} entries must be strings or objects with a 'change'")


def read_unreleased_fragment(path: Path) -> list[dict[str, object] | str]:
    return parse_unreleased_fragment(read_json(path), str(path))


def parse_unreleased_fragment(data: object, source: str) -> list[dict[str, object] | str]:
    if is_none_kind_fragment(data):
        return []
    if isinstance(data, dict):
        if set(data) - {"change", "platforms", "kind"}:
            raise ChangelogError(f"{source} accepts only 'change', 'platforms' and 'kind'")
        return [validate_entry(data, source)]
    raise ChangelogError(f"{source} must contain a non-empty 'change' string or 'kind': '{NONE_KIND}'")


def read_release_file(path: Path) -> dict[str, object]:
    data = read_json(path)
    if not isinstance(data, dict):
        raise ChangelogError(f"{path} must contain a JSON object")

    version = require_version(data.get("version"))
    release_date = require_date(data.get("date"))
    entries = data.get("changes")
    if not isinstance(entries, list):
        raise ChangelogError(f"{path} must contain a 'changes' list")
    changes = [validate_entry(entry, str(path)) for entry in entries]

    return {
        "version": version,
        "date": release_date,
        "changes": changes,
    }


def unreleased_fragment_paths() -> list[Path]:
    if not UNRELEASED_DIR.exists():
        return []
    return sorted(path for path in UNRELEASED_DIR.glob("*.json") if path.is_file())


def release_file_paths() -> list[Path]:
    if not RELEASES_DIR.exists():
        return []
    return sorted(path for path in RELEASES_DIR.glob("*.json") if path.is_file())


def validate() -> None:
    for path in unreleased_fragment_paths():
        read_unreleased_fragment(path)

    seen_versions: set[str] = set()
    for path in release_file_paths():
        release = read_release_file(path)
        version = str(release["version"])
        if version in seen_versions:
            raise ChangelogError(f"duplicate release version {version}")
        seen_versions.add(version)
        if path.stem != version:
            raise ChangelogError(f"{path} filename must match its version field")


def fragments_added_after(cutoff: datetime, source_commit: str = "HEAD") -> set[str]:
    """Names of unreleased fragments that reached main after `cutoff`.

    Uses first-parent history, so a fragment dates from the merge that put it
    on main, not from its branch commit. Returns nothing when history cannot
    answer: a cutoff in the future, no git, or a checkout too shallow to reach
    the cutoff (every fragment would then look new and old notes would repeat).
    """
    if cutoff.tzinfo is None:
        raise ChangelogError("fragment cutoff must be timezone-aware")
    if cutoff >= datetime.now(timezone.utc):
        return set()
    git = ["git", "-C", str(ROOT)]
    try:
        reaches_cutoff = subprocess.run(
            [*git, "log", "--first-parent", "-1", "--format=%H", f"--until={cutoff.isoformat()}", source_commit],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        if not reaches_cutoff:
            return set()
        log_output = subprocess.run(
            [*git, "log", "--first-parent", "--diff-merges=first-parent", "--diff-filter=A",
             f"--since={cutoff.isoformat()}", "--format=%x00%cI", "--name-only", source_commit, "--",
             str(UNRELEASED_DIR.relative_to(ROOT))],
            capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError, ValueError):
        return set()
    names: set[str] = set()
    for block in log_output.split("\0")[1:]:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if lines and datetime.fromisoformat(lines[0]) > cutoff:
            names.update(Path(line).name for line in lines[1:])
    return names


def source_commit_for_build(version: str, build: str, store: str) -> str | None:
    """Resolve the existing strict release-tag identity; never infer source from main.

    Automatic builds without a version/build tag have no source receipt available
    to this script. Conflicting legacy/mobile and platform tags are also unknown.
    """
    version = require_version(version)
    if store not in STORES or not re.fullmatch(r"[1-9][0-9]*", build):
        return None
    git = ["git", "-C", str(ROOT)]
    sources = set()
    try:
        for platform in (store, "mobile"):
            tag = f"refs/tags/v{version}+{build}-{platform}-cm"
            result = subprocess.run([*git, "rev-parse", "--verify", f"{tag}^{{commit}}"],
                                    capture_output=True, text=True)
            if result.returncode == 0:
                sources.add(result.stdout.strip())
        if len(sources) != 1:
            return None
        source = sources.pop()
        main_history = subprocess.run([*git, "rev-list", "--first-parent", "HEAD"],
                                      check=True, capture_output=True, text=True).stdout.splitlines()
        return source if source in main_history else None
    except (OSError, subprocess.CalledProcessError):
        return None


def source_commit_time(source_commit: str | None) -> datetime | None:
    if source_commit is None or not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        return None
    try:
        value = subprocess.run(
            ["git", "-C", str(ROOT), "show", "-s", "--format=%cI", source_commit],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is not None else None
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None


def release_since(
    version: str, release_date: str, added_after: datetime | None, *, source_commit: str | None = None
) -> dict[str, object]:
    """Build a read-only snapshot of the candidate, independently for each store.

    Both fragment history and contents come from that exact build's source, never
    the newer train checkout. Missing source/boundary produces generic notes.
    Manual collect() remains the explicit, durable release-file workflow.
    """
    release = {"version": require_version(version), "date": require_date(release_date), "changes": []}
    source_time = source_commit_time(source_commit)
    if source_time is None:
        return release
    release["notes_source_time"] = source_time.isoformat()
    if added_after is None:
        return release
    changes = []
    for name in sorted(fragments_added_after(added_after, source_commit)):
        fragment = UNRELEASED_DIR.relative_to(ROOT) / name
        result = subprocess.run(["git", "-C", str(ROOT), "show", f"{source_commit}:{fragment}"],
                                capture_output=True, text=True)
        if result.returncode != 0:
            # A manually collected/removed fragment has no candidate snapshot.
            # Do not replace it with potentially changed text from the checkout.
            return release
        try:
            changes.extend(parse_unreleased_fragment(json.loads(result.stdout), str(fragment)))
        except json.JSONDecodeError as exc:
            raise ChangelogError(f"{fragment} is not valid JSON at the candidate source") from exc
    release["changes"] = changes
    return release


def collect(version: str, release_date: str) -> dict[str, object]:
    """Fold unreleased fragments into releases/<version>.json.

    Every fragment is validated before anything is written. When the release
    file already exists (mobile marketing versions are collected more than
    once), new fragment entries are appended after the previously collected
    ones in fragment filename order; existing entries — including their
    platform tags — are never replaced. An existing release with no new
    fragments is left untouched.
    """
    version = require_version(version)
    release_date = require_date(release_date)

    fragment_paths = unreleased_fragment_paths()
    fragment_entries = [(path, read_unreleased_fragment(path)) for path in fragment_paths]

    release_path = RELEASES_DIR / f"{version}.json"
    if release_path.is_file():
        existing = read_release_file(release_path)
        if str(existing["version"]) != version:
            raise ChangelogError(f"{release_path} version field does not match its filename")
        if not fragment_paths:
            return existing
        entries = list(existing["changes"])
        for _, fragment in fragment_entries:
            entries.extend(fragment)
        release = {"version": version, "date": str(existing["date"]), "changes": entries}
    else:
        if not fragment_paths:
            raise ChangelogError(f"no unreleased fragments and no release file for version {version}")
        entries: list[dict[str, object] | str] = []
        for _, fragment in fragment_entries:
            entries.extend(fragment)
        release = {"version": version, "date": release_date, "changes": entries}

    write_json(release_path, release)
    for path, _ in fragment_entries:
        path.unlink()
    return release


def entries_for_store(entries: list[dict[str, object] | str], store: str) -> list[str]:
    """Text lines for one store: drop entries restricted to other stores."""
    lines: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            lines.append(entry)
            continue
        platforms = entry.get("platforms")
        if isinstance(platforms, list) and store not in platforms:
            continue
        change = entry.get("change")
        if isinstance(change, str):
            lines.append(change)
    return lines


def cross_platform_guard(text: str, store: str) -> None:
    """Fail when the OTHER platform's name leaks into this store's notes.

    Apple rejects such notes under Guideline 2.3.10; Play users should not be
    advertised the other platform's features either. A platform tag on the
    entry is the release mechanism: text that legitimately needs the word
    (e.g. "iOS-only fix" in the iOS notes) must carry the right "platforms"
    tag so it never reaches the other store, but within its own store's notes
    the bare platform word is still rejected — reword it ("iPhone recording"
    in iOS notes is fine because iPhone IS this store; it is Android notes
    that must not say it).
    """
    match = OTHER_PLATFORM_MENTION_RE[store].search(text)
    if match:
        raise ChangelogError(
            f"{store} store notes mention the other platform (matched {match.group(0)!r}); "
            "Apple rejects cross-platform release notes under Guideline 2.3.10. Tag the entry "
            "with the right 'platforms' list in app/changelog/releases/<version>.json."
        )


def ios_notes(entries: list[dict[str, object] | str]) -> str:
    changes = entries_for_store(entries, "ios")
    lines = [f"- {change}" for change in changes]
    while lines and len("\n".join(lines)) > IOS_NOTES_LIMIT:
        lines.pop()
    if not lines:
        raise ChangelogError(f"first changelog line alone exceeds the iOS {IOS_NOTES_LIMIT}-character limit")
    text = "\n".join(lines)
    cross_platform_guard(text, "ios")
    return text


def android_notes(entries: list[dict[str, object] | str]) -> str:
    changes = entries_for_store(entries, "android")
    text = ""
    for change in changes:
        candidate = change if not text else f"{text}; {change}"
        if len(candidate) > ANDROID_NOTES_LIMIT:
            break
        text = candidate
    if not text:
        first = changes[0] if changes else ""
        prefix = first[:ANDROID_NOTES_LIMIT]
        boundary = -1
        for match in re.finditer(r"\s", prefix):
            boundary = match.start()
        truncated = prefix[:boundary].strip() if boundary > 0 else ""
        if not truncated:
            raise ChangelogError(
                f"first changelog line has no whole word within the Android {ANDROID_NOTES_LIMIT}-character limit"
            )
        text = truncated
    cross_platform_guard(text, "android")
    return text


def store_notes(version: str, platform: str, *, release_path: Path | None = None) -> str:
    """Derive the store submission text for an already-collected release.

    This is the only place authored lines are fitted to a store character
    budget; the durable releases/<version>.json is never rewritten. Entries
    tagged with a "platforms" list ship only to those stores, and a
    cross-platform mention in the derived text fails closed (Apple Guideline
    2.3.10). A release collected from only `kind: none` fragments yields the
    generic fallback.
    """
    version = require_version(version)
    if platform not in STORES:
        raise ChangelogError(f"store must be one of: {', '.join(STORES)}")
    release_path = release_path or RELEASES_DIR / f"{version}.json"
    if not release_path.is_file():
        raise ChangelogError(f"missing release file: {release_path}")
    release = read_release_file(release_path)
    if str(release["version"]) != version:
        raise ChangelogError(f"{release_path} version field does not match {version}")
    entries = list(release["changes"])
    if not entries_for_store(entries, platform):
        return EMPTY_RELEASE_NOTES
    if platform == "ios":
        return ios_notes(entries)
    return android_notes(entries)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("validate")

    collect_parser = subparsers.add_parser("collect")
    collect_parser.add_argument("--version", required=True)
    collect_parser.add_argument("--date", default=date.today().strftime("%Y-%m-%d"))

    notes_parser = subparsers.add_parser("store-notes")
    notes_parser.add_argument("--version", required=True)
    notes_parser.add_argument("--store", required=True, choices=STORES)

    args = parser.parse_args()

    try:
        if args.command == "validate":
            validate()
        elif args.command == "collect":
            release = collect(args.version, args.date)
            print(json.dumps(release, indent=2, ensure_ascii=False))
        elif args.command == "store-notes":
            print(store_notes(args.version, args.store))
    except ChangelogError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

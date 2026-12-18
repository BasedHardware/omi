#!/usr/bin/env python3
"""Require tracked screenshot references for added or modified UI source files.

UI source is rendered UI, not all client code: see UI_PATH_RE and is_ui_source.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

EVIDENCE_ROOT = ".agent-artifacts/ui-evidence/"
# Path rules shared with the UI author approval gate (.github/scripts/ui-author-approval.cjs).
UI_PATHS = json.loads((Path(__file__).resolve().parent / "ui-paths.json").read_text(encoding="utf-8"))
# Where rendered UI lives. These are the paths the UI author approval gate treats as UI
# (.github/scripts/ui-author-approval.cjs), kept inside the client trees this check has always covered.
# Client logic outside them (services, providers, API clients, models) changes no pixels and needs no screenshot.
UI_ASSET_SUFFIXES = (".tsx", ".jsx", ".vue", ".css", ".scss", ".html", ".svg", ".png", ".jpg", ".webp")
UI_PATH_RE = re.compile(
    r"app/lib/(?:pages|widgets|ui|l10n)/.+\.dart"
    r"|desktop/macos/Desktop/Sources/(?:.*/)?(?:Views|Components|Theme|UI)/.+\.swift"
    r"|desktop/macos/Desktop/Sources/.*(?:View|ViewController|Window|Panel)\.swift"
    r"|desktop/windows/src/renderer/.+\.(?:tsx|jsx|css|scss|html|svg|png|jpg|webp)"
    r"|desktop/windows/src/.+\.tsx"
)
UI_ASSET_ROOTS = ("web/frontend/src/",)
# Generated API clients, exempt in the approval gate too.
GENERATED_API_FILES = frozenset(UI_PATHS["generated_api_files"])
TEST_SOURCE_RE = re.compile(UI_PATHS["test_source"])
# Internal tools (the admin.omi.me dashboard) are not customer UI.
INTERNAL_UI_PREFIXES = tuple(UI_PATHS["internal_ui_prefixes"])
# String tables: app_en.arb is the source; a fill of any other locale, made without touching it, needs no
# screenshot, and neither does a table edit that only deletes lines.
L10N_EN_SOURCE = UI_PATHS["l10n"]["english_source"]
L10N_LOCALE_RE = re.compile(UI_PATHS["l10n"]["locale_file"])
L10N_TABLE_RE = re.compile(UI_PATHS["l10n"]["table"])
# Any other macOS Swift source is UI when it imports a UI framework or declares a view type. Read from the
# pushed commit; a file that cannot be read counts as UI.
# Any other Dart file under app/lib is UI when it declares a widget, a painter or a route, or opens a dialog or sheet
# (app/lib/main.dart and a dozen files under startup/, utils/ and services/ do). Read from the pushed commit.
DART_SOURCE_RE = re.compile(r"app/lib/.+\.dart")
# Pure non-UI helpers under app/lib/pages/ (analytics, telemetry, mixins, services, controllers, helpers) need
# no screenshot when their source imports and references no UI.
DART_ANALYTICS_PATH_RE = re.compile(UI_PATHS["dart_non_ui_helper"]["path"])
DART_ANALYTICS_UI_IMPORT_RE = re.compile(UI_PATHS["dart_non_ui_helper"]["ui_import"], re.M)
DART_ANALYTICS_UI_SYMBOL_RE = re.compile(UI_PATHS["dart_non_ui_helper"]["ui_symbol"])
DART_UI_RE = re.compile(
    r"\bextends\s+(?:\w+\.)?(?:StatelessWidget|StatefulWidget|State<|HookWidget|ConsumerWidget|ConsumerStatefulWidget"
    r"|InheritedWidget|RenderObjectWidget|CustomPainter|CustomClipper|PageRoute|ModalRoute|PopupRoute|\w*Widget\b)"
    r"|\bWidget\s+\w+\s*\(|\bWidget\s+get\b|\bList<Widget>|\bWidgetBuilder\b|\bInlineSpan\b|\bTextSpan\s*\("
    r"|\bshow(?:Dialog|ModalBottomSheet|CupertinoDialog|CupertinoModalPopup|GeneralDialog|BottomSheet|Menu)\b"
    r"|\bScaffoldMessenger\b|\bSnackBar\s*\(|\brunApp\s*\(|\b(?:Material|Cupertino|Widgets)App\b"
    r"|\bThemeData\b|\bTextStyle\s*\(|\bColor\s*\(|\bColors\.|\bBuildContext\b"
)
SWIFT_SOURCE_RE = re.compile(r"desktop/macos/Desktop/Sources/.+\.swift")
SWIFT_UI_RE = re.compile(
    r"\bimport\s+(?:SwiftUI|AppKit|Cocoa|UIKit)\b"
    r"|:\s*(?:[\w.]+\s*,\s*)*(?:NSView|NSViewController|NSPanel|NSWindow|UIView|UIViewController)\b"
)
PLATFORMS = "mobile-android|mobile-ios|desktop-macos|desktop-windows|web"
IMAGE_RE = re.compile(
    rf"(?P<ordinal>[0-9]{{3}})-(?P<platform>{PLATFORMS})-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.png"
)
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff", ".avif", ".heic"}
# GitHub does not render repo-relative image paths in a PR description, so a
# reference may also be an absolute URL pinned to a commit SHA (branch names are
# rejected: they move, and the image would silently change or disappear).
COMMIT_URL_PREFIX = (
    r"https://raw\.githubusercontent\.com/[\w.-]+/[\w.-]+/[0-9a-f]{7,40}/"
    r"|https://github\.com/[\w.-]+/[\w.-]+/(?:raw|blob)/[0-9a-f]{7,40}/"
)
BODY_IMAGE_RE = re.compile(
    rf"(?:(?<![\w./-])\.?/?|(?:{COMMIT_URL_PREFIX}))"
    r"(\.agent-artifacts/ui-evidence/[^\s<>\"'`()\[\]?#]+\.png)(?=$|[\s<>\"'`()\[\]?#.,])"
)
ESCAPE_RE = re.compile(r"UI-Evidence: none(?: -- \S[^\r\n]*)?")
CONTRACT = """UI evidence contract:
- Added/modified UI source (pages, widgets, views, styles; not client services or tests) requires at least
  one PR-body image reference that exists in git at HEAD.
- A reference is a repo-relative path or a commit-pinned URL to it. Only the URL renders on GitHub:
  https://raw.githubusercontent.com/<owner>/<repo>/<commit-sha>/.agent-artifacts/ui-evidence/...png
- Store tracked screenshots in .agent-artifacts/ui-evidence/<pr-number-or-branch-slug>/.
- Filename: <NNN>-<platform>-<slug>.png; NNN is a zero-padded 3-digit ordinal starting at 001.
- Platforms: mobile-android, mobile-ios, desktop-macos, desktop-windows, web.
- Slug: lowercase kebab-case, at most 40 characters, describing the screen/state.
- Each directory contains evidence.json (JSON, 2-space indent, trailing newline):
  {"version": 1, "images": [{"file": "001-desktop-macos-chat-home.png", "platform": "desktop-macos", "description": "Chat home", "captured_by": "agent", "source": "visual-audit"}]}
- captured_by: agent|human; source: visual-audit|playwright-e2e|screencapture|manual.
- Every added image must have a valid filename and be listed in its sibling evidence.json.
- Image contents are not inspected.
- Mobile Flutter renders: use `app/test/helpers/render_shells.dart` (`pumpHomeShell`, `pumpOnboardingShell`,
  `pumpSheetOnShell`, `--dart-define=OMI_RENDER_OUTPUT=<dir>`) so Home, onboarding, and sheets render in
  realistic app context instead of bare Scaffolds.
Remediation:
1. Save a screenshot with the filename above and add its entry to the sibling evidence.json.
2. git add .agent-artifacts/ui-evidence/<pr-number-or-branch-slug>/ and commit the evidence.
3. Add the image to the PR body pinned to a commit that contains it, so it renders on GitHub:
   ![Chat home](https://raw.githubusercontent.com/<owner>/<repo>/<commit-sha>/.agent-artifacts/ui-evidence/<pr-number-or-branch-slug>/001-desktop-macos-chat-home.png)
   (A bare repo-relative path also satisfies this gate, but GitHub shows it as a broken image.)
4. If evidence genuinely does not apply, add an exact line: UI-Evidence: none
   Optionally explain: UI-Evidence: none -- <reason>
   This escape waives the body reference only; added images still require valid filenames/manifests.
5. Before a PR exists, write the draft body to /tmp/pr-body.md and push with:
   OMI_PR_BODY_FILE=/tmp/pr-body.md git push
   Or validate with: scripts/pr-preflight --pr-body-file /tmp/pr-body.md"""


def clean_git_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, env=clean_git_env(), check=True, capture_output=True, encoding="utf-8"
    )
    return result.stdout


def is_ui_source(relative: str, source: str | None = None) -> bool:
    """Whether a changed path is rendered UI. ``source`` is a Swift or Dart file's text when the caller has it;
    without it, a client file that no path rule places counts as UI."""
    if relative in GENERATED_API_FILES or TEST_SOURCE_RE.search(relative) or relative.startswith(INTERNAL_UI_PREFIXES):
        return False
    if UI_PATH_RE.fullmatch(relative):
        if DART_ANALYTICS_PATH_RE.fullmatch(relative):
            return (
                source is None
                or DART_ANALYTICS_UI_IMPORT_RE.search(source) is not None
                or DART_ANALYTICS_UI_SYMBOL_RE.search(source) is not None
            )
        return True
    if relative.startswith(UI_ASSET_ROOTS) and relative.endswith(UI_ASSET_SUFFIXES):
        return True
    if SWIFT_SOURCE_RE.fullmatch(relative):
        return source is None or SWIFT_UI_RE.search(source) is not None
    if DART_SOURCE_RE.fullmatch(relative):
        return source is None or DART_UI_RE.search(source) is not None
    return False


def content_source(root: Path, head: str, relative: str) -> str | None:
    """The text of a Swift or Dart client file that content rules classify, or None (which counts as UI)."""
    needs_content = DART_ANALYTICS_PATH_RE.fullmatch(relative) or (
        not UI_PATH_RE.fullmatch(relative)
        and (SWIFT_SOURCE_RE.fullmatch(relative) or DART_SOURCE_RE.fullmatch(relative))
    )
    if not needs_content:
        return None
    try:
        return git(root, "show", f"{head}:{relative}")
    except (subprocess.CalledProcessError, UnicodeError):
        return None


def diff_paths(root: Path, base: str, head: str, statuses: str) -> set[str]:
    output = git(root, "diff", "--name-only", "-z", "--no-renames", f"--diff-filter={statuses}", f"{base}...{head}")
    return set(output.split("\0")) - {""}


def evidence_files(root: Path, head: str) -> set[str]:
    # Regular tracked blobs only: a directory or symlink is not screenshot evidence.
    records = git(root, "ls-tree", "-rz", head, "--", EVIDENCE_ROOT).split("\0")
    return {record.split("\t", 1)[1] for record in records if record.startswith(("100644 blob ", "100755 blob "))}


def validate_added_image(root: Path, head: str, relative: str, tracked: set[str]) -> list[str]:
    path = PurePosixPath(relative)
    match = IMAGE_RE.fullmatch(path.name)
    directory = relative[len(EVIDENCE_ROOT):].split("/")[0]
    if (
        match is None
        or match.group("ordinal") == "000"
        or len(match.group("slug")) > 40
        or len(path.parts) != 4
        or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", directory) is None
    ):
        return [f"{relative}: invalid screenshot directory or filename"]
    if relative not in tracked:
        return [f"{relative}: screenshot must be a regular tracked file at {head}"]
    manifest_path = str(path.parent / "evidence.json")
    if manifest_path not in tracked:
        return [f"{relative}: missing sibling {manifest_path} at {head}"]
    try:
        manifest = json.loads(git(root, "show", f"{head}:{manifest_path}"))
    except (ValueError, UnicodeError):
        return [f"{manifest_path}: invalid JSON"]
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("version")) is not int
        or manifest["version"] != 1
        or not isinstance(manifest.get("images"), list)
    ):
        return [f"{manifest_path}: expected version 1 and an images array"]
    entries = [item for item in manifest["images"] if isinstance(item, dict) and item.get("file") == path.name]
    if len(entries) != 1:
        return [f"{manifest_path}: must list {path.name} exactly once"]
    entry = entries[0]
    if (
        entry.get("platform") != match.group("platform")
        or not isinstance(entry.get("description"), str)
        or not entry["description"].strip()
        or entry.get("captured_by") not in ("agent", "human")
        or entry.get("source") not in ("visual-audit", "playwright-e2e", "screencapture", "manual")
    ):
        return [f"{manifest_path}: invalid metadata for {path.name}"]
    return []


def translation_fill(relative: str, changed: set[str]) -> bool:
    """A non-English string table changed without app_en.arb, so no English text a reviewer sees changed."""
    match = L10N_LOCALE_RE.fullmatch(relative)
    locale = match.group(1) if match else None
    return bool(locale) and locale != "en" and not locale.startswith("en_") and L10N_EN_SOURCE not in changed


def l10n_deletion_only(root: Path, base: str, head: str, relative: str) -> bool:
    """A per-locale string table edit that adds no line: keys and members are only removed.

    Excludes app_localizations.dart (the supportedLocales registry) so deleting a locale stays gated.
    """
    if not L10N_LOCALE_RE.fullmatch(relative):
        return False
    fields = git(root, "diff", "--numstat", "--no-renames", f"{base}...{head}", "--", relative).split()
    return len(fields) >= 3 and fields[0] == "0" and fields[1] not in ("0", "-")


def evaluate(root: Path, base: str, head: str, changed: set[str], body_file: Path | None) -> list[str]:
    active = diff_paths(root, base, head, "AM")
    if not any(
        is_ui_source(path, content_source(root, head, path))
        and not translation_fill(path, changed)
        and not l10n_deletion_only(root, base, head, path)
        for path in changed & active
    ):
        return []
    tracked = evidence_files(root, head)
    failures = []
    added = diff_paths(root, base, head, "A")
    for relative in sorted(added):
        if relative.startswith(EVIDENCE_ROOT) and PurePosixPath(relative).suffix.lower() in IMAGE_SUFFIXES:
            failures.extend(validate_added_image(root, head, relative, tracked))
    body = body_file.read_text(encoding="utf-8") if body_file and body_file.is_file() else ""
    escaped = any(ESCAPE_RE.fullmatch(line) for line in body.splitlines())
    referenced = any(match.group(1) in tracked for match in BODY_IMAGE_RE.finditer(body))
    if not escaped and not referenced:
        failures.append(
            "UI source changed, but the PR body has no tracked UI screenshot reference or exact "
            "UI-Evidence: none line (body may be empty/absent)."
        )
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--changed-files", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--pr-body-file", type=Path)
    args = parser.parse_args()
    try:
        changed = {line.strip() for line in args.changed_files.read_text(encoding="utf-8").splitlines() if line.strip()}
        failures = evaluate(args.root, args.base, args.head, changed, args.pr_body_file)
    except (OSError, UnicodeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"FAIL: UI evidence: {error}\n{CONTRACT}", file=sys.stderr)
        return 2
    if failures:
        print(
            "FAIL: UI evidence\n" + "\n".join(f"- {failure}" for failure in failures) + "\n" + CONTRACT,
            file=sys.stderr,
        )
        return 1
    print("OK: UI evidence contract satisfied (or no added/modified UI source).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

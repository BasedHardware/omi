"""Publish the registry checker's deadline warnings to one GitHub issue."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

TITLE = "Feature flag deadlines approaching"
MARKER = "<!-- omi-feature-flag-deadline-tracker -->"
DATE = r"\d{4}-\d{2}-\d{2}"
DUE_SOON = re.compile(
    rf"FLAG_DUE_SOON key=(.+?) owner=(.+) kind=(review|ramp) due=({DATE}) breaks=({DATE})"
)


def code_span(value: str) -> str:
    delimiter = "`" * (max((len(run) for run in re.findall(r"`+", value)), default=0) + 1)
    return f"{delimiter} {value} {delimiter}"


def render_deadlines(output: str, registry_url: str) -> tuple[str, bool]:
    upcoming = []
    past_due: dict[str, list[dict]] = {}
    budget = []
    for line in output.splitlines():
        if line.startswith(("FLAG_BUDGET_PAST_DUE ", "FLAG_BUDGET_DUE_SOON ")):
            tag, _, payload = line.partition(" ")
            row = json.loads(payload)
            state = "passed" if tag == "FLAG_BUDGET_PAST_DUE" else "approaching"
            budget.append(
                f"- {code_span(row['name'])} — owner {code_span(row['owner'])}, review_by {row['review_by']} ({state})."
            )
        elif line.startswith("FLAG_PAST_DUE "):
            row = json.loads(line.removeprefix("FLAG_PAST_DUE "))
            past_due.setdefault(row["key"], []).append(row)
        elif line.startswith("FLAG_DUE_SOON "):
            match = DUE_SOON.fullmatch(line)
            if not match:
                raise ValueError(f"Invalid deadline warning: {line}")
            key, owner, kind, due, breaks = match.groups()
            upcoming.append(
                f"- {code_span(key)} ({kind}) — owner {code_span(owner)}, due {due}, grace ends {breaks} UTC."
            )

    lines = [MARKER, f"[Feature flag registry]({registry_url})", ""]
    if upcoming:
        lines.extend(
            [
                "## Approaching deadlines",
                "",
                "Owners, please ramp, retire, or add one extension where eligible.",
                "",
                *upcoming,
            ]
        )
    if past_due:
        lines.extend(["", "## Past the deadline and grace period", ""])
        for key, deadlines in sorted(past_due.items()):
            row = deadlines[0]
            label = " (baseline debt)" if row["baseline"] else ""
            dates = ", ".join(
                f"{item['kind']} due {item['due']}, grace ended {item['breaks']} UTC" for item in deadlines
            )
            lines.append(
                f"- {code_span(key)}{label} — owner {code_span(row['owner'])}. "
                f"{dates}. Required action: {row['required_action']}."
            )
    if budget:
        lines.extend(
            [
                "",
                "## Pipeline flag budget reviews",
                "",
                "Rows of `backend/config/flag_budget.json` (ADR 0009). Owners, please renew `review_by` with a "
                "reason or delete the flag. These rows are reported here and do not fail CI.",
                "",
                *budget,
            ]
        )
    if not upcoming and not past_due and not budget:
        lines.append("No feature flag deadlines are in the warning window or past grace.")
    return "\n".join(lines) + "\n", bool(upcoming or past_due or budget)


def github_api(endpoint: str, *args: str, payload: dict[str, str] | None = None) -> str:
    command = ["gh", "api", endpoint, *args]
    if payload is not None:
        command.extend(["--input", "-"])
    result = subprocess.run(
        command,
        input=json.dumps(payload) if payload is not None else None,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    return result.stdout


def sync_issue(repo: str, body: str, has_deadlines: bool) -> None:
    endpoint = f"repos/{repo}/issues"
    # Include closed issues and avoid the search index so consecutive runs see the same issue.
    pages = json.loads(github_api(
        f"{endpoint}?state=all&creator=github-actions%5Bbot%5D&per_page=100",
        "--paginate",
        "--slurp",
    ))
    issue = next(
        (
            issue
            for page in pages
            for issue in page
            if "pull_request" not in issue and (issue["body"] or "").startswith(MARKER)
        ),
        None,
    )
    if issue is None:
        if has_deadlines:
            github_api(endpoint, "--method", "POST", payload={"title": TITLE, "body": body})
        return

    payload = {"body": body}
    if has_deadlines and issue["state"] == "closed":
        payload["state"] = "open"
    if issue["body"] != body or "state" in payload:
        github_api(f"{endpoint}/{issue['number']}", "--method", "PATCH", payload=payload)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check_output", type=Path)
    parser.add_argument("repo")
    parser.add_argument("check_status", type=int)
    args = parser.parse_args()
    output = args.check_output.read_text(encoding="utf-8")
    # Schema errors can stop the checker before it emits any deadline information.
    if not any(re.fullmatch(r"FLAG_OVERDUE_COUNT n=\d+", line) for line in output.splitlines()):
        parser.exit(1, "The registry checker did not complete its deadline scan.\n")
    registry_url = f"https://github.com/{args.repo}/blob/main/backend/docs/feature-flag-registry.md"
    body, has_deadlines = render_deadlines(output, registry_url)
    if has_deadlines or args.check_status == 0:
        sync_issue(args.repo, body, has_deadlines)
    return args.check_status


if __name__ == "__main__":
    raise SystemExit(main())

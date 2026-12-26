"""Compare the runtime ledgers with the admitted release's migrations, read by a short-lived Job.

Never relay raw client logs.
"""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PHASES = ("ledger-before", "ledger-after", "apply-approved")

# Return one complete JSON document, including for empty ledgers. A truncated log cannot pass.
SQL = """
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '5s';
WITH actual(ledger, filename, sha) AS (
  SELECT 'queue', version, checksum FROM public.queue_schema
  UNION ALL SELECT 'session', name, checksum FROM public.schema_sessionstore
)
SELECT json_build_array(
  to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
  coalesce(json_agg(json_build_array(ledger, filename,
    CASE WHEN sha ~ '^[a-f0-9]{64}$' THEN sha END)), '[]')
) FROM actual WHERE current_database() = 'workerd';
ROLLBACK;
"""


def inventory(root):
    expected = {}
    for ledger, path in (("queue", "queue"), ("session", "adapters/sessionstore")):
        files = list((root / path / "migrations").glob("*.sql"))
        if not files:
            raise ValueError(f"empty {ledger} inventory")
        for file in files:
            expected[ledger, file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
    return expected


def held_back(root, expected):
    """Files that `workerd migrate` passes over. Releases before the list have none."""
    names = root / "adapters/sessionstore/held_migrations.txt"
    held = {("session", name) for name in names.read_text().split()} if names.exists() else set()
    if held - expected.keys():
        raise ValueError("held file is not a migration")
    return held


def unapproved(root, expected, missing, approved):
    """SQL a full `workerd migrate` would execute now whose bytes are not approved: the pending files, plus the
    privacy files, which have no ledger and are replayed each time."""
    files = {f"{ledger}/{name}": expected[ledger, name] for ledger, name in missing}
    for file in (root / "adapters/sessionprivacy/migrations").glob("*.sql"):
        files[f"privacy/{file.name}"] = hashlib.sha256(file.read_bytes()).hexdigest()
    return sorted(name for name, sha in files.items() if sha not in approved)


def job(name):
    # Same pinned client as backend-go-checks. Only the runtime URL enters the pod.
    container = {
        "name": "ledger",
        "image": "mirror.gcr.io/library/postgres:16@sha256:a58e0deb74f7f4e9241cabc21dc18b9ba9d1e6d311fe099edbfd52fc8692c811",
        "command": ["/bin/sh", "-ec"],
        "args": ['exec psql -XqAtw -v ON_ERROR_STOP=1 -d "$DATABASE_URL" -c "$1" 2>/dev/null', "ledger", SQL],
        "env": [{"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {
            "name": "prod-omi-workerd-runtime", "key": "DATABASE_URL",
        }}}],
        "securityContext": {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                            "capabilities": {"drop": ["ALL"]}},
        "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}, "limits": {"memory": "256Mi"}},
    }
    pod = {
        "restartPolicy": "Never", "automountServiceAccountToken": False,
        "securityContext": {"runAsNonRoot": True, "runAsUser": 999, "seccompProfile": {"type": "RuntimeDefault"}},
        "containers": [container],
    }
    return {
        "apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name},
        "spec": {"activeDeadlineSeconds": 120, "backoffLimit": 0, "ttlSecondsAfterFinished": 600,
                 "template": {"spec": pod}},
    }


def observe(phase):
    name = f"workerd-{phase}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    kubectl = ["kubectl", "-n", "prod-omi-backend"]
    subprocess.run([*kubectl, "create", "-f", "-"], input=json.dumps(job(name)), text=True, check=True)
    subprocess.run([*kubectl, "wait", "--for=condition=complete", f"job/{name}", "--timeout=150s"], check=True)
    return json.loads(subprocess.check_output([*kubectl, "logs", f"job/{name}"]))


def compare(phase, expected, observation, held=frozenset()):
    utc, rows = observation
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", utc) or not isinstance(rows, list):
        raise ValueError("invalid observation")
    actual = {}
    for ledger, name, sha in rows:
        key = ledger, name
        if ledger not in ("queue", "session") or not isinstance(name, str) or key in actual:
            raise ValueError("invalid ledger row")
        actual[key] = sha if isinstance(sha, str) and re.fullmatch("[a-f0-9]{64}", sha) else "invalid"

    missing = sorted(expected.keys() - actual.keys() - held)
    counts = {"queue": 0, "session": 0}
    lines = [f"{phase} observed {utc}"]
    # Before a migration something must be pending; after it nothing may be. An approved install allows both.
    ok = {"ledger-before": bool(missing), "ledger-after": not missing, "apply-approved": True}[phase]
    for key in sorted(expected.keys() | actual.keys()):
        ledger, name = key
        if key not in actual:
            result = "missing" if key in missing else "held"
        elif key not in expected:
            result = "unexpected"
            ok = False
        elif actual[key] != expected[key]:
            result = "drift"
            ok = False
        else:
            counts[ledger] += 1
            result = "match"
        lines.append(f"{ledger} {json.dumps(name)} {result} recorded={actual.get(key, '-')} pinned={expected.get(key, '-')}")
    pending = ", ".join(f"{ledger}/{name}" for ledger, name in missing)
    lines.append(f"missing files: {pending or 'none'}")
    totals = Counter(ledger for ledger, _ in expected)
    lines.append("matches " + " ".join(f"{ledger}={counts[ledger]}/{totals[ledger]}" for ledger in counts))
    return ok, "\n".join(lines), missing


def main(phase, approved=None):
    if phase not in PHASES or (phase == "apply-approved") != bool(
        re.fullmatch("[0-9a-f]{64}(,[0-9a-f]{64})*", approved or "")
    ):
        raise SystemExit("Invalid ledger phase")
    try:
        root = Path("backend-go/internal")
        expected = inventory(root)
        held = held_back(root, expected)
        ok, report, missing = compare(phase, expected, observe(phase), held)
        if phase == "apply-approved":
            refused = unapproved(root, expected, missing, approved.split(","))
            # An approved file that the migration would pass over is a mistake, not a success.
            refused += sorted(f"{ledger}/{name} (held)" for ledger, name in held if expected[ledger, name] in approved)
            report += f"\nunapproved SQL: {', '.join(refused) or 'none'}"
            ok = ok and not refused
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
        raise SystemExit("Ledger or release inventory unreadable. Hold migration and installs.") from None
    print(report)  # Step summaries are not readable through the API; the job log is.
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print("\n".join("    " + line for line in report.splitlines()), file=summary)
    if not ok:
        raise SystemExit("Unexpected ledger state. See job summary. Hold migration and installs.")


if __name__ == "__main__":
    main(*sys.argv[1:])

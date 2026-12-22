"""Read the #29421 ledgers from a short-lived Job. Never relay raw client logs."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

# SHA-256 of the sorted ledger/filename and checksum lines from SCA-10220 ledger-check.sql.
INVENTORY = "b7f64b6ebb838f291ef1dff3471b06608c872ab2654a59483a1b1bd31f2e67af"
TARGETS = {("session", "015_summary_cohort.sql"), ("session", "020_summary_cohort_deletions.sql")}
PHASES = {"ledger-before": TARGETS, "ledger-after": set()}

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
        for file in (root / path / "migrations").glob("*.sql"):
            expected[ledger, file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
    manifest = "".join(f"{ledger}/{name} {sha}\n" for (ledger, name), sha in sorted(expected.items()))
    if hashlib.sha256(manifest.encode()).hexdigest() != INVENTORY:
        raise ValueError("inventory differs from #29421")
    return expected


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


def observe():
    name = f"workerd-ledger-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    kubectl = ["kubectl", "-n", "prod-omi-backend"]
    subprocess.run([*kubectl, "create", "-f", "-"], input=json.dumps(job(name)), text=True, check=True)
    subprocess.run([*kubectl, "wait", "--for=condition=complete", f"job/{name}", "--timeout=150s"], check=True)
    return json.loads(subprocess.check_output([*kubectl, "logs", f"job/{name}"]))


def compare(phase, expected, observation):
    utc, rows = observation
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", utc) or not isinstance(rows, list):
        raise ValueError("invalid observation")
    actual = {}
    for ledger, name, sha in rows:
        key = ledger, name
        if ledger not in ("queue", "session") or not isinstance(name, str) or key in actual:
            raise ValueError("invalid ledger row")
        actual[key] = sha if isinstance(sha, str) and re.fullmatch("[a-f0-9]{64}", sha) else "invalid"

    missing = expected.keys() - actual.keys()
    counts = {"queue": 0, "session": 0}
    lines = [f"{phase} observed {utc}"]
    ok = missing == PHASES[phase]
    for key in sorted(expected.keys() | actual.keys()):
        ledger, name = key
        if key in missing:
            result = "missing"
        elif key not in expected:
            result = "unexpected"
            ok = False
        elif actual[key] != expected[key]:
            result = "drift"
            ok = False
        else:
            counts[ledger] += 1
            if key not in TARGETS:
                continue
            result = "match"
        lines.append(f"{ledger} {json.dumps(name)} {result} recorded={actual.get(key, '-')} pinned={expected.get(key, '-')}")
    lines.append(f"matches queue={counts['queue']}/6 session={counts['session']}/18")
    return ok, "\n".join(lines)


def main(phase):
    if phase not in PHASES:
        raise SystemExit("Invalid ledger phase")
    try:
        expected = inventory(Path("backend-go/internal"))
        ok, report = compare(phase, expected, observe())
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
        raise SystemExit("Ledger or pinned inventory unreadable. Hold migration and installs.") from None
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print("\n".join("    " + line for line in report.splitlines()), file=summary)
    if not ok:
        raise SystemExit("Unexpected ledger state. See job summary. Hold migration and installs.")


if __name__ == "__main__":
    main(sys.argv[1])

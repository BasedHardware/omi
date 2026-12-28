#!/usr/bin/env python3
"""Minimal `bq` CLI substitute for the Cloud Run finops job.

The laptop path shells out to the real `bq` CLI. Cloud Run Jobs have no bundled
gcloud/bq, so this stub translates exactly the invocations backend/scripts/finops
uses into google-cloud-bigquery API calls under ADC (the job's runtime SA).
Anything unrecognised exits non-zero with a clear message instead of guessing.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from contextlib import contextmanager


def die(msg: str, code: int = 2) -> None:
    sys.stderr.write("bq-stub: %s\n" % msg)
    sys.exit(code)


def parse_args(argv: list[str]) -> dict:
    flags = {"positional": []}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-f", "-t"):
            flags[a[1:]] = True
        elif a.startswith("--"):
            if "=" in a:
                k, v = a[2:].split("=", 1)
                flags[k] = v
            else:
                flags[a[2:]] = True
        else:
            flags["positional"].append(a)
        i += 1
    return flags


def table_ref(parts: list[str]) -> str:
    """Accept project.dataset.table / project:dataset.table / dataset.table."""
    joined = ".".join(parts)
    return joined.replace(":", ".", 1)


def client():
    from google.cloud import bigquery

    return bigquery.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT") or None)


def _lock_bucket():
    import cloudrun
    from google.cloud import storage

    return storage.Client(project=cloudrun.PROJECT).bucket(os.environ["FINOPS_LOCK_BUCKET"])


def _marker_name(lease: str) -> str:
    return "locks/unit-cost/%s.pending" % lease


@contextmanager
def loader_job():
    """The loader submits serially. Reserve its single durable slot before jobs.insert."""
    lease = os.getenv("FINOPS_LOADER_LEASE")
    if not lease:
        yield {"job_id_prefix": "finops_stub_"}
        return
    job_id = "finops_stub_" + uuid.uuid4().hex
    marker = _lock_bucket().blob(_marker_name(lease))
    if owner := os.getenv("FINOPS_BOOK_OWNER"):
        marker.metadata = {"owner": owner}
    marker.upload_from_string(job_id, if_generation_match=0)
    yield {"job_id": job_id, "location": "US"}
    # Only a successful result() clears the slot. An interrupted RPC may have committed.
    marker.delete(if_generation_match=marker.generation)


def drain_loader(lease: str, *, cancel: bool = True, owner: str = "") -> bool:
    """Cancel only after local writers stop. A preflight check must leave live jobs alone."""
    marker = _lock_bucket().get_blob(_marker_name(lease))
    if marker is None:
        return True
    # Concurrent snapshots can race to create the same marker. The loser must
    # never cancel the winner's job.
    if owner and (marker.metadata or {}).get("owner") != owner:
        return False
    job_id = marker.download_as_text(if_generation_match=marker.generation)
    if not re.fullmatch(r"finops_stub_[0-9a-f]{32}", job_id):
        raise ValueError("invalid FinOps job marker")
    import cloudrun
    from google.cloud import bigquery

    c = bigquery.Client(project=cloudrun.PROJECT)
    # Cancellation is asynchronous. A missing job may still be in flight at submission.
    for attempt in range(16):
        job = c.get_job(job_id, location="US", retry=None, timeout=10)
        if job.state == "DONE":
            marker.delete(if_generation_match=marker.generation)
            return True
        if not cancel:
            return False
        if attempt == 0:
            c.cancel_job(job_id, location="US", retry=None, timeout=10)
        time.sleep(1)
    return False


def cmd_query(flags: dict) -> None:
    # validate input before touching optional deps so misuse fails with a clear message
    sql = sys.stdin.read()
    if not sql.strip():
        die("query requires SQL on stdin")
    from google.cloud import bigquery

    c = client()
    job_config = bigquery.QueryJobConfig()
    if flags.get("dry_run"):
        job_config.dry_run = True
    if flags.get("maximum_bytes_billed"):
        job_config.maximum_bytes_billed = int(flags["maximum_bytes_billed"])
    if flags.get("job_timeout_ms"):
        job_config.job_timeout_ms = int(flags["job_timeout_ms"])
    if flags.get("dry_run"):
        job = c.query(sql, job_config=job_config, job_id_prefix="finops_stub_")
        print(json.dumps({"dryRun": True, "totalBytesProcessed": job.total_bytes_processed}))
        return
    with loader_job() as options:
        job = c.query(sql, job_config=job_config, **options)
        job.result()
    fmt = flags.get("format", "json")
    if fmt in ("none",):
        return
    rows = [dict(r) for r in job.result(timeout=1800)]
    if fmt == "csv":
        w = csv_writer(rows)
        sys.stdout.write(w)
    else:
        sys.stdout.write(json.dumps(rows, default=str))


def csv_writer(rows: list[dict]) -> str:
    import csv
    import io

    if not rows:
        return ""
    buf = io.StringIO()
    cols = list(rows[0].keys())
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


def stage_table(ref: str) -> str:
    ref = ref.replace(":", ".", 1)
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project or not re.fullmatch(re.escape(project) + r"\.omi_finops\._stage_[a-z0-9_]+_[0-9a-f]{12}", ref):
        die("expected a FinOps staging table in the current project")
    return ref


def cmd_load(flags: dict) -> None:
    from google.cloud import bigquery

    pos = flags["positional"]
    if len(pos) != 2 or not flags.get("noautodetect") or flags.get("replace"):
        die("load requires --noautodetect <existing stage> <path>")
    ref, path = stage_table(pos[0]), pos[1]
    c = client()
    cfg = bigquery.LoadJobConfig()
    cfg.source_format = bigquery.SourceFormat.NEWLINE_DELIMITED_JSON
    cfg.create_disposition = bigquery.CreateDisposition.CREATE_NEVER
    cfg.write_disposition = bigquery.WriteDisposition.WRITE_APPEND
    with open(path, "rb") as fh, loader_job() as options:
        job = c.load_table_from_file(fh, ref, job_config=cfg, **options)
        job.result()
    sys.stderr.write("loaded %s\n" % ref)


def cmd_show(flags: dict) -> None:
    from google.cloud import bigquery

    pos = flags["positional"]
    if not pos:
        die("show requires a resource")
    ref = pos[0].replace(":", ".", 1)
    c = client()
    try:
        if flags.get("dataset"):
            ds = c.get_dataset(ref)
            print(json.dumps({"location": ds.location, "datasetReference": ds.reference.to_api_repr()}))
            return
        if "-j" in flags or flags.get("job"):
            job = c.get_job(ref)
            print(json.dumps(job.to_api_repr(), default=str))
            return
        t = c.get_table(ref)
        print(json.dumps(t.to_api_repr(), default=str))
    except Exception as e:  # noqa: BLE001
        die("show %s failed: %s" % (ref, e), 1)


def cmd_mk(flags: dict) -> None:
    from google.cloud import bigquery

    pos = flags["positional"]
    if flags.get("dataset"):
        ref = pos[-1].replace(":", ".", 1)
        c = client()
        ds = bigquery.Dataset(ref)
        ds.location = flags.get("location", "US")
        c.create_dataset(ds, exists_ok=True)
        sys.stderr.write("dataset %s ready\n" % ref)
        return
    if flags.get("table"):
        if len(pos) < 2:
            die("mk --table requires <ref> <schema>")
        ref, schema = pos[0].replace(":", ".", 1), pos[1]
        c = client()
        cols = []
        for spec in schema.split(","):
            name, typ = spec.split(":", 1)
            typ = {"FLOAT": "FLOAT64", "BOOLEAN": "BOOL"}.get(typ, typ)
            cols.append(bigquery.SchemaField(name, typ))
        t = bigquery.Table(ref, cols)
        t.time_partitioning = bigquery.TimePartitioning(field="date")
        c.create_table(t, exists_ok=True)
        sys.stderr.write("table %s ready\n" % ref)
        return
    die("mk requires --dataset or --table")


def cmd_rm(flags: dict) -> None:
    pos = flags["positional"]
    if not (flags.get("f") and flags.get("t") and len(pos) == 1):
        die("unsupported rm form")
    ref = stage_table(pos[0])
    client().delete_table(ref, not_found_ok=True)


def main() -> None:
    argv = sys.argv[1:]
    # peel --project_id=P wherever it appears
    proj = None
    rest = []
    for a in argv:
        if a.startswith("--project_id="):
            proj = a.split("=", 1)[1]
        else:
            rest.append(a)
    if proj:
        os.environ["GOOGLE_CLOUD_PROJECT"] = proj
    if not rest:
        die("no command given")
    cmd, flags = rest[0], parse_args(rest[1:])
    handlers = {
        "query": cmd_query,
        "load": cmd_load,
        "show": cmd_show,
        "mk": cmd_mk,
        "rm": cmd_rm,
    }
    h = handlers.get(cmd)
    if not h:
        die("bq-stub does not implement %r; the cloud path must not shell to real bq" % cmd)
    h(flags)


if __name__ == "__main__":
    main()

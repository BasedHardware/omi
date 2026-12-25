"""Single-use Cloud Run job for private, streamed support DSAR preparation.

Run with python -m scripts.support.dsar_job. No request arguments or links.
"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import json
import logging
import os
import sys
from pathlib import Path

from utils.support import dsar_export, dsar_parts

_APPROVAL = Path("/var/run/dsar/approval.json")


def main() -> int:
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        if (
            len(sys.argv) != 1
            or not os.environ.get("CLOUD_RUN_EXECUTION")
            or os.getenv("CLOUD_RUN_TASK_COUNT") != "1"
            or os.getenv("CLOUD_RUN_TASK_INDEX") != "0"
            or os.getenv("CLOUD_RUN_TASK_ATTEMPT") != "0"
        ):
            raise dsar_parts.PartError("Requires a single approved task")
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            counts = dsar_export.prepare_parts(dsar_parts.Approval.model_validate_json(_APPROVAL.read_bytes()))
    except Exception:
        print('{"status":"failed"}')
        return 1
    finally:
        logging.disable(previous)
    print(json.dumps({"status": "prepared", **counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

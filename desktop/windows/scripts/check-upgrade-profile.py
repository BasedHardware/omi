"""Exercise a local-only conversation in the disposable Windows install check."""

import os
from pathlib import Path
import sqlite3
import sys
import time


def check(stage: str, profile: Path) -> None:
    if (
        os.environ.get("OMI_RUNNER_ENVIRONMENT") != "github-hosted"
        or os.environ.get("RUNNER_OS") != "Windows"
        or os.environ.get("GITHUB_ACTIONS") != "true"
        or profile.resolve().parent != Path(os.environ["RUNNER_TEMP"]).resolve()
        or not profile.name.startswith("omi-login-")
    ):
        raise RuntimeError("Expected an isolated Actions runner profile")
    db = (profile / "omi.db").resolve(strict=True)
    if db.parent != profile.resolve():
        raise RuntimeError("Expected a profile-local database")
    seed = stage == "seed"
    connection = sqlite3.connect(db.as_uri() + ("?mode=rw" if seed else "?mode=ro"), uri=True)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        marker = ("upgrade-smoke", "Test recording before the Windows upgrade", "local_only")
        if seed:
            if version != 2:
                raise RuntimeError(f"Unexpected baseline schema {version}")
            now = int(time.time() * 1000)
            with connection:
                connection.execute(
                    "INSERT INTO local_conversation (id, transcript, sync_state, started_at, ended_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (*marker, now - 1000, now, now),
                )
        elif stage == "verify":
            # The old client only applies migrations 1 and 2. A stale DB left
            # untouched by the new app must fail even if it still has the row.
            rows = connection.execute(
                "SELECT id, transcript, sync_state FROM local_conversation WHERE id = ?", (marker[0],)
            ).fetchall()
            if version < 3 or rows != [marker]:
                raise RuntimeError("Missing migration or altered local-only conversation")
        else:
            raise ValueError(stage)
        print(f"{stage} succeeded on profile schema {version}")
    finally:
        connection.close()


if __name__ == "__main__":
    check(sys.argv[1], Path(sys.argv[2]))

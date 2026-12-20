"""Tests for migrations_additive.py (ruling: ANX ev_e278407d08dca124e343212db88251e8)."""
import importlib.util
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location("migrations_additive", Path(__file__).with_name("migrations_additive.py"))
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


class ClassifyTests(unittest.TestCase):
    def additive(self, sql):
        return m.classify(sql)[0]

    def test_additive_statements(self):
        for sql in (
            "ALTER TABLE sessions ADD COLUMN journal_generation bigint;",
            "-- note; with a semicolon\nALTER TABLE session_chunks ADD COLUMN x double precision NULL;",
            "ALTER TABLE t ADD COLUMN a numeric(10, 2), ADD COLUMN IF NOT EXISTS b text[];",
            "ALTER TABLE t ADD COLUMN at timestamp with time zone;",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS i ON sessions (uid, last_chunk_at) WHERE deleted_at IS NULL;",
            "CREATE UNIQUE INDEX CONCURRENTLY i ON sessions USING btree (uid);",
            # 014: a new table, an index on it and a nullable column.
            "CREATE TABLE soniox_staging (\n path text COLLATE \"C\" PRIMARY KEY\n"
            "  CHECK (path ~ '^/(files|transcriptions)/x;y--z$'),\n retry_at timestamptz NOT NULL\n);\n"
            "CREATE INDEX soniox_staging_due ON soniox_staging(retry_at);\n"
            "ALTER TABLE session_chunks ADD COLUMN result_revision bigint;",
        ):
            self.assertEqual(m.classify(sql), (True, "additive"), sql)

    def test_everything_else_is_not_additive(self):
        for sql in (
            "",
            "DROP TABLE sessions;",
            "ALTER TABLE sessions DROP COLUMN kind;",
            "ALTER TABLE sessions ALTER COLUMN kind TYPE bigint;",
            "ALTER TABLE sessions ALTER COLUMN kind SET NOT NULL;",
            "ALTER TABLE sessions ADD COLUMN kind text NOT NULL;",
            "ALTER TABLE sessions ADD COLUMN kind text DEFAULT 'x';",
            "ALTER TABLE sessions ADD COLUMN kind text CHECK (kind <> '');",
            "ALTER TABLE sessions ADD COLUMN owner text REFERENCES users(uid);",
            "ALTER TABLE sessions ADD COLUMN n bigint GENERATED ALWAYS AS IDENTITY;",
            "ALTER TABLE sessions ADD COLUMN a bigint, DROP COLUMN b;",
            "ALTER TABLE sessions ADD CONSTRAINT c CHECK (a > 0);",
            "ALTER TABLE sessions ADD PRIMARY KEY (uid);",
            "CREATE INDEX i ON sessions (uid);",                       # locks writes on an existing table
            "CREATE TABLE t (uid text REFERENCES sessions(uid));",
            "CREATE TABLE t AS SELECT * FROM sessions;",
            "CREATE TABLE t (a int) INHERITS (sessions);",
            "UPDATE sessions SET kind = 'wal';",
            "DELETE FROM sessions;",
            "INSERT INTO t VALUES (1);",
            "CREATE OR REPLACE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;",
            "/* hidden */ ALTER TABLE t ADD COLUMN a int;",
            "ALTER TABLE t ADD COLUMN a int; TRUNCATE t;",
            "ALTER TABLE t ADD COLUMN a text; COMMENT ON COLUMN t.a IS 'x';",
            "ALTER TABLE t ADD COLUMN a text COLLATE \"C\";",
            "CREATE SEQUENCE s;",
            "ALTER TABLE t ADD COLUMN a 'unterminated;",
        ):
            self.assertFalse(self.additive(sql), sql)

    def test_a_new_file_must_sort_after_every_applied_one(self):
        applied = ["014_soniox_staging.sql", "016_journal_generation.sql", "017_backfill_purge.sql", "README.md"]
        self.assertFalse(m.sorts_after_applied("015_record.sql", applied)[0])        # #29332
        self.assertFalse(m.sorts_after_applied("017_backfill_purge.sql", applied + ["018_x.sql"])[0])
        self.assertTrue(m.sorts_after_applied("018_gpu_first_check.sql", applied)[0])
        self.assertTrue(m.sorts_after_applied("001_first.sql", [])[0])

    def test_content_hash_follows_bytes(self):
        self.assertEqual(m.content_hash(b"a"), m.content_hash(b"a"))
        self.assertNotEqual(m.content_hash(b"a"), m.content_hash(b"a "))
        self.assertTrue(m.content_hash(b"").startswith("sha256:"))



class MainTest(unittest.TestCase):
    """Runs the check against a throwaway repository."""

    DIR = "backend-go/internal/adapters/sessionstore/migrations"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        for name in ("014_a.sql", "016_b.sql", "017_c.sql"):
            self.write(name, "ALTER TABLE sessions ADD COLUMN x bigint;\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        self.enterContext(mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request"}))

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def write(self, name, sql):
        path = self.repo / self.DIR / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(sql)

    def run_check(self, name, sql, labels):
        self.write(name, sql)
        self.git("add", "-A")
        self.git("commit", "-qm", name)
        with mock.patch.object(m, "pr_labels", lambda: labels), redirect_stdout(StringIO()), \
                redirect_stderr(StringIO()) as err:
            return m.main(["migrations_additive.py", self.base]), err.getvalue()

    def test_an_additive_migration_that_sorts_last_passes_without_a_label(self):
        self.assertEqual(self.run_check("018_d.sql", "ALTER TABLE sessions ADD COLUMN y text;\n", set())[0], 0)

    def test_a_new_migration_below_an_applied_one_needs_the_label(self):
        # #29332: a new 015 below the applied 016/017.
        code, err = self.run_check("015_d.sql", "ALTER TABLE sessions ADD COLUMN y text;\n", set())
        self.assertEqual(code, 1)
        self.assertIn("deploy-approved", err)

    def test_a_destructive_migration_needs_the_label(self):
        self.assertEqual(self.run_check("018_d.sql", "DROP TABLE sessions;\n", set())[0], 1)

    def test_deploy_approved_passes_a_destructive_migration(self):
        self.assertEqual(self.run_check("018_d.sql", "DROP TABLE sessions;\n", {"deploy-approved"})[0], 0)

    def test_before_a_pull_request_exists_it_only_warns(self):
        code, err = self.run_check("018_d.sql", "DROP TABLE sessions;\n", None)
        self.assertEqual(code, 0)
        self.assertIn("warning", err)

    def test_push_and_merge_queue_runs_skip(self):
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "merge_group"}):
            self.assertEqual(self.run_check("018_d.sql", "DROP TABLE sessions;\n", set())[0], 0)


if __name__ == "__main__":
    unittest.main()

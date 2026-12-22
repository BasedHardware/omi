package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"net/url"
	"os"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// readerGrants is deploy/apid/sql/apid-reader-grants.sql with its psql variables bound as
// psql binds :"name" (a quoted identifier).
func readerGrants(t *testing.T, role, database, schema string) string {
	t.Helper()
	return grantFile(t, "apid-reader-grants.sql", role, database, schema)
}

func grantFile(t *testing.T, name, role, database, schema string) string {
	t.Helper()
	raw, err := os.ReadFile("../../deploy/apid/sql/" + name)
	if err != nil {
		t.Fatal(err)
	}
	sql := strings.NewReplacer(`:"role"`, pgx.Identifier{role}.Sanitize(), `:"database"`, pgx.Identifier{database}.Sanitize(),
		`:"schema"`, pgx.Identifier{schema}.Sanitize()).Replace(string(raw))
	if strings.Contains(sql, `:"`) || strings.Contains(sql, `:'`) || strings.Contains(sql, `\`) {
		t.Fatal("unbound psql variable or meta-command in the grant file")
	}
	return sql
}

// TestReaderGrants applies the grant file to a fresh NOSUPERUSER login and runs, as that
// login, everything synchttp-receipts-wait does in Postgres: the startup schema check, the
// readiness ping, the tenant-scoped bp_go_ status read and the poller's batched read. A
// write as that login is refused. The second login is named like the IAM database user
// apid-runtime@based-hardware.iam, so the file's identifier quoting is exercised.
func TestReaderGrants(t *testing.T) {
	suffix := strings.ToLower(rand.Text()[:12])
	for _, role := range []string{"apid_reader_" + suffix, "apid-reader-" + suffix + "@based-hardware.iam"} {
		t.Run(role, func(t *testing.T) { checkReaderGrants(t, role) })
	}
}

func checkReaderGrants(t *testing.T, role string) {
	t.Helper()
	admin := audioDatabase(t)
	ctx := t.Context()
	pool, err := pgxpool.New(ctx, admin)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	password := rand.Text()
	ident := pgx.Identifier{role}.Sanitize()
	if _, err = pool.Exec(ctx, "CREATE ROLE "+ident+" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION PASSWORD '"+password+"'"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		bg := context.WithoutCancel(t.Context())
		cleanup, openErr := pgxpool.New(bg, admin)
		if openErr != nil {
			t.Error(openErr)
			return
		}
		defer cleanup.Close()
		if _, dropErr := cleanup.Exec(bg, "DROP OWNED BY "+ident+"; DROP ROLE "+ident); dropErr != nil {
			t.Error(dropErr)
		}
	})
	var database string
	if err = pool.QueryRow(ctx, "SELECT current_database()").Scan(&database); err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(admin)
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword(role, password)
	t.Setenv("APID_DATABASE_URL", u.String())
	if err = new(batch).openQueue(ctx, true); err == nil {
		t.Fatal("a login without the grants passed the startup schema check")
	}
	grants := readerGrants(t, role, database, "public")
	for range 2 { // Idempotent.
		if _, err = pool.Exec(ctx, grants); err != nil {
			t.Fatal(err)
		}
	}

	// Seed one pending Go Batch upload as the owner of the tables.
	t.Setenv("APID_DATABASE_URL", admin)
	owner := &batch{}
	if err = owner.openQueue(ctx, true); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := owner.close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	const uid = "grant-owner"
	key := session.Key(uid, 1800000000, sha256.Sum256([]byte("grants")))
	if err = owner.jobs.Tenant(ctx, uid, func(sc *queue.Scope) error {
		_, _, admitErr := sessionstore.New(owner.audioPool, owner.jobs).Admit(ctx, sc.Admitting(), session.Chunk{UID: uid, Key: key,
			CaptureStart: 1800000000, CaptureEnd: 1800000001, State: session.Pending, Route: session.GPU,
			Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
		return admitErr
	}); err != nil {
		t.Fatal(err)
	}
	handle := key.UploadID()

	// Everything below runs as the reader, through the unit's own constructors.
	t.Setenv("APID_DATABASE_URL", u.String())
	reader := &batch{}
	if err = reader.openQueue(ctx, true); err != nil { // includes sessionstore.Ready
		t.Fatalf("startup schema check as reader: %v", err)
	}
	defer func() {
		if closeErr := reader.close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	if err = reader.jobs.Ping(ctx); err != nil {
		t.Fatal(err)
	}
	var who string
	var super bool
	if err = reader.audioPool.QueryRow(ctx, "SELECT current_user, rolsuper FROM pg_roles WHERE rolname=current_user").Scan(&who, &super); err != nil || who != role || super {
		t.Fatalf("connected as %q super=%v: %v", who, super, err)
	}
	var retentionRead bool
	if err = reader.audioPool.QueryRow(ctx, "SELECT has_any_column_privilege('session_record_retention', 'SELECT')").Scan(&retentionRead); err != nil || retentionRead {
		t.Fatalf("reader access to retention columns = %v: %v", retentionRead, err)
	}
	store := sessionstore.New(reader.audioPool, reader.jobs)
	status, err := sessionStatus(reader.jobs, store)(ctx, apitest.CallForTest(t, uid), handle)
	if err != nil || status.JobID != handle || status.State != "queued" {
		t.Fatalf("status as reader: %+v %v", status, err)
	}
	finished := sessionFinished(store)
	waited := []syncreceipts.Session{{Owner: uid, Handle: handle}}
	got, err := finished(ctx, waited)
	if err != nil || len(got) != 0 {
		t.Fatalf("poller read as reader: %v %v", got, err)
	}
	if _, err = pool.Exec(ctx, "UPDATE session_chunks SET state='failed' WHERE uid=$1", uid); err != nil {
		t.Fatal(err)
	}
	if got, err = finished(ctx, waited); err != nil || len(got) != 1 {
		t.Fatalf("poller read after settlement: %v %v", got, err)
	}

	// Writes are refused: a direct update and the admission path.
	_, err = reader.audioPool.Exec(ctx, "UPDATE session_chunks SET state='pending' WHERE uid=$1", uid)
	if pgErr, ok := errors.AsType[*pgconn.PgError](err); !ok || pgErr.Code != "42501" {
		t.Fatalf("update as reader: %v", err)
	}
	err = reader.jobs.Tenant(ctx, uid, func(sc *queue.Scope) error {
		_, _, admitErr := store.Admit(ctx, sc.Admitting(), session.Chunk{UID: uid, Key: session.Key(uid, 1, sha256.Sum256([]byte("x"))),
			CaptureStart: 1, CaptureEnd: 2, State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/b", Generation: 1}})
		return admitErr
	})
	if pgErr, ok := errors.AsType[*pgconn.PgError](err); !ok || pgErr.Code != "42501" {
		t.Fatalf("admission as reader: %v", err)
	}
}

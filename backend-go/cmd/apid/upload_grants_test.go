package main

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"net/url"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// TestUploadGrants applies the reader and upload grant files to a fresh NOSUPERUSER login
// named like the IAM database user and runs synchttp-upload as that login: the startup
// check, every recorded upload with its retry, a staging failure whose cleanup reads
// ownership, the free-allowance reservation, and an epoch handback with
// pending work (TestUploadGrantsDrainedHandback drains one). Writes the path never makes
// are refused.
func TestUploadGrants(t *testing.T) {
	f, r := uploadLogin(t)
	ctx := t.Context()
	admin := f.admin

	// A staging failure after the original exists: the cleanup reads SQL ownership.
	items := recordedUploads(t)
	f.objects.fail = 3
	if out := f.post(t, items[2], ""); out.Code != 503 || len(f.objects.staged) != 0 {
		t.Fatalf("partial failure: %d %s, objects %d", out.Code, out.Body, len(f.objects.staged))
	}
	f.objects.fail = 0
	admitted := 0
	for _, item := range items {
		out := f.post(t, item, "")
		switch {
		case item.Error != "":
			if out.Code != 400 {
				t.Fatalf("%s: %d %s", item.Case, out.Code, out.Body)
			}
			continue
		case out.Code == 503 && item.Case == "opus":
			continue // no decoder in this build
		case out.Code != 202:
			t.Fatalf("%s: %d %s", item.Case, out.Code, out.Body)
		}
		admitted++
		retry := f.post(t, item, "")
		if retry.Code != 202 || !strings.Contains(retry.Body.String(), fmt.Sprint(item.Start["job_id"])) {
			t.Fatalf("%s retry: %d %s", item.Case, retry.Code, retry.Body)
		}
	}
	var receipts, reservations int
	if err := admin.QueryRow(ctx, `SELECT (SELECT count(*) FROM session_external_receipts WHERE committed),
		(SELECT count(*) FROM session_audio_reservations WHERE request_key LIKE 'intro:%')`).Scan(&receipts, &reservations); err != nil ||
		admitted < 3 || receipts != admitted || reservations != 1 {
		t.Fatalf("admitted %d, receipts %d, reservations %d: %v", admitted, receipts, reservations, err)
	}

	// A paused intake refuses admission and seals nothing.
	f.open(t, false)
	if out := f.post(t, items[0], ""); out.Code != 503 {
		t.Fatalf("paused: %d %s", out.Code, out.Body)
	}
	var sealed bool
	if err := admin.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM session_engine_seals WHERE uid=$1)", uploadOwner).Scan(&sealed); err != nil || sealed {
		t.Fatalf("seal %v: %v", sealed, err)
	}

	// SealEpoch can inspect the recording fence, never its history or payload.
	var readable []string
	var writable bool
	if err := r.uploadPool.QueryRow(ctx, `SELECT
		ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid='session_record_retention'::regclass
			AND attnum > 0 AND NOT attisdropped AND has_column_privilege(attrelid, attnum, 'SELECT') ORDER BY attname),
		has_any_column_privilege('session_record_retention', 'INSERT, UPDATE, REFERENCES')
			OR has_table_privilege('session_record_retention', 'DELETE, TRUNCATE, TRIGGER')`).Scan(&readable, &writable); err != nil ||
		strings.Join(readable, ",") != "blocked,conversation_id,uid" || writable {
		t.Fatalf("upload retention columns %v, writable=%v: %v", readable, writable, err)
	}

	for _, write := range []string{
		"DELETE FROM session_chunks",
		"DELETE FROM sessions",
		"DELETE FROM session_external_receipts",
		"DELETE FROM session_privacy_purges",
		"UPDATE sessions SET deleted_at=now()",
		"UPDATE sessions SET closed_at=now()",
		"UPDATE sessions SET conversation_id=NULL",
		"UPDATE sessions SET summary_obligated_at=now()",
		"UPDATE sessions SET summary_obligated_rev='other'",
		"UPDATE session_chunks SET result=NULL",
		"UPDATE queue_tenants SET check_after=now()",
		"UPDATE session_external_receipts SET cancelled=true",
		"INSERT INTO session_owner_privacy(uid) VALUES ('x')",
		"INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('x','y')",
		"INSERT INTO queue_jobs(job_key) VALUES ('x')",
		"TRUNCATE session_external_parts",
		"SELECT nextval('session_claim_token')",
		"SELECT nextval('queue_lease_token')",
		"SELECT * FROM queue_jobs LIMIT 1",
		"CREATE TABLE apid_upload_probe(x int)",
	} {
		_, err := r.uploadPool.Exec(ctx, write)
		if pgErr, ok := errors.AsType[*pgconn.PgError](err); !ok || pgErr.Code != "42501" {
			t.Errorf("%s as the upload login: %v", write, err)
		}
	}
}

// TestUploadGrantsPausedIntakePreservesReceipts shows a paused intake never copies receipts.
func TestUploadGrantsPausedIntakePreservesReceipts(t *testing.T) {
	f, _ := uploadLogin(t)
	for _, seed := range []string{"INSERT INTO queue_tenants(uid) VALUES ($1)",
		`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
		VALUES ($1,repeat('a',64),2,'bp_go_'||repeat('a',64),ARRAY['part'],true)`} {
		if _, err := f.admin.Exec(t.Context(), seed, uploadOwner); err != nil {
			t.Fatal(err)
		}
	}
	f.ramp(t, 0)
	f.open(t, false)
	if out := f.post(t, recordedUploads(t)[0], ""); out.Code != 503 {
		t.Fatalf("paused: %d %s", out.Code, out.Body)
	}
	if p := f.owner(t); p["batch_engine"] != "go" || p["go_batch_handback_cursor"] != nil ||
		f.db.Exists(t, "users/"+uploadOwner+"/sync_content_ledger/"+strings.Repeat("a", 64)) {
		t.Fatalf("paused intake moved the owner or copied receipts: %v", p)
	}
}

type loginUploads struct {
	uploads
	admin *pgxpool.Pool
}

// uploadLogin is the upload fixture rebound to a new login that holds only the two grant
// files. Before the upload file, the reader grants alone fail the startup check.
func uploadLogin(t *testing.T) (loginUploads, *batch) {
	t.Helper()
	f := loginUploads{uploads: openUpload(t)}
	f.admin = f.b.audioPool
	ctx := t.Context()
	role := "apid-upload-" + strings.ToLower(rand.Text()[:12]) + "@based-hardware.iam"
	ident := pgx.Identifier{role}.Sanitize()
	password := rand.Text()
	if _, err := f.admin.Exec(ctx, "CREATE ROLE "+ident+" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION PASSWORD '"+password+"'"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if _, err := f.admin.Exec(context.WithoutCancel(ctx), "DROP OWNED BY "+ident+"; DROP ROLE "+ident); err != nil {
			t.Error(err)
		}
	})
	var database string
	if err := f.admin.QueryRow(ctx, "SELECT current_database()").Scan(&database); err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(f.admin.Config().ConnString())
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword(role, password)
	t.Setenv("APID_DATABASE_URL", u.String())
	open := func() (*batch, error) {
		b := &batch{uploadObjects: f.objects, docs: f.db.Store, primary: f.primary("")}
		openErr := b.openUploads(ctx)
		b.docs = nil // the bench closes it
		t.Cleanup(func() {
			if closeErr := b.close(); closeErr != nil {
				t.Error(closeErr)
			}
		})
		return b, openErr
	}
	if _, err = f.admin.Exec(ctx, readerGrants(t, role, database, "public")); err != nil {
		t.Fatal(err)
	}
	if _, err = open(); err == nil {
		t.Fatal("reader grants alone passed the upload startup check")
	}
	for range 2 { // Idempotent.
		if _, err = f.admin.Exec(ctx, grantFile(t, "apid-upload-grants.sql", role, database, "public")); err != nil {
			t.Fatal(err)
		}
	}
	r, err := open()
	if err != nil {
		t.Fatalf("upload startup as %s: %v", role, err)
	}
	if r.deletions == nil {
		t.Fatal("startup did not open the delete marks")
	}
	var who string
	var super bool
	if err = r.uploadPool.QueryRow(ctx, "SELECT current_user, rolsuper FROM pg_roles WHERE rolname=current_user").Scan(&who, &super); err != nil || who != role || super {
		t.Fatalf("connected as %q super=%v: %v", who, super, err)
	}
	f.b.jobs, f.b.audioPool, f.b.uploadPool, f.b.deletions = r.jobs, r.audioPool, r.uploadPool, r.deletions
	f.bind(t)
	return f, r
}

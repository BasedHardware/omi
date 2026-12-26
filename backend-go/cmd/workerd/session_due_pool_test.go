package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestDuePoolIsSeparateAndBounded(t *testing.T) {
	f := newHandoverFixture(t)
	credentials := filepath.Join(t.TempDir(), "credentials.json")
	if err := os.WriteFile(credentials, []byte(`{"type":"authorized_user","client_id":"test","client_secret":"test","refresh_token":"test"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("GOOGLE_APPLICATION_CREDENTIALS", credentials)
	cfg := config{databaseURL: f.pool.Config().ConnString(), firestoreProject: strings.Split(f.db.Raw.Doc("users/owner").Path, "/")[1]}
	store, _, _, closeStores, err := openSessionStores(t.Context(), t.Context(), cfg, f.gpu.queue,
		newSessionFirestoreAccounting(prometheus.NewRegistry()), slog.Default())
	if err != nil {
		t.Fatal(err)
	}
	defer closeStores()
	if store.DueReads == nil || store.DueReads.Config().MaxConns != 1 {
		t.Fatal("usage scan needs one dedicated connection")
	}
	conn, err := store.DueReads.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	if err = store.Ready(ctx); err != nil {
		t.Fatal(err)
	}
}

// Hold the clock row in Postgres until every deletion check and the purge
// have finished. A second publication must still return committed receipts.
func TestDuePoolBusyDoesNotDelayDeletion(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	ctx := t.Context()
	store := f.gpu.store
	err := openDueReads(ctx, store, f.gpu.queue, f.pool.Config())
	if err != nil {
		t.Fatal(err)
	}
	pool := store.DueReads
	defer pool.Close()
	defer store.DueTenants.Close()
	f.exec(`INSERT INTO owner_usage(uid) VALUES ('owner') ON CONFLICT DO NOTHING;
 UPDATE sessions SET conversation_id='bound';
 INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES
 ('owner','monthly:2026-12','2026-12','processing',6),('owner','claimat:speech_due','','none',0);
 UPDATE session_chunks SET state='complete',speech_seconds=6,settled_at=now(),
 metadata=metadata||'{"speech_due":true,"free_settled":true,"free_period":"2026-12","free_reserved":10,"client_device_id":"ios_0123abcd"}'`)
	card := f.db.Raw.Doc("users/owner/conversations/bound")
	if _, err = card.Set(ctx, map[string]any{"deleted": false}); err != nil {
		t.Fatal(err)
	}
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if e := tx.Rollback(ctx); e != nil && !errors.Is(e, pgx.ErrTxClosed) {
			t.Error(e)
		}
	}()
	if _, err = tx.Exec(ctx, "SELECT FROM session_audio_reservations WHERE request_key='claimat:speech_due' FOR UPDATE"); err != nil {
		t.Fatal(err)
	}
	var pid int32
	if err = pool.QueryRow(ctx, "SELECT pg_backend_pid()").Scan(&pid); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { _, _, _, readErr := store.OwnerSpeech(ctx, "owner"); done <- readErr }()
	wait, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	for {
		var blocked bool
		if err = tx.QueryRow(wait, "SELECT pg_backend_pid()=ANY(pg_blocking_pids($1))", pid).Scan(&blocked); err != nil {
			t.Fatal(err)
		}
		if blocked {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	check := func(want error) {
		t.Helper()
		f.tenant(func(a queue.Admitting) error {
			key := handoverKey()
			for stage, err := range map[string]error{
				"before":  store.CheckVendorSend(ctx, a, key, sessionstore.BeforeGrant),
				"post":    store.CheckSonioxPost(ctx, a, string(key)),
				"after":   store.CheckVendorSend(ctx, a, key, sessionstore.AfterReply),
				"receipt": store.CheckVendorDeletion(ctx, a, "", key.UploadID()),
			} {
				if !errors.Is(err, want) {
					t.Fatalf("%s: %v, want %v", stage, err, want)
				}
			}
			return nil
		})
	}
	check(nil)
	if _, err = card.Set(ctx, map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	check(session.ErrDeleted)
	if err = f.privacy.EnqueueConversation(ctx, "owner", "bound"); err != nil {
		t.Fatal(err)
	}
	for range 4 {
		f.exec("UPDATE session_privacy_purges SET retry_at=now()")
		if _, err = f.privacy.Purge(ctx, sessionprivacy.Eraser{Begin: noHold, Remove: func(context.Context, string, string) error { return nil }}); err != nil {
			t.Fatal(err)
		}
	}
	read, stop := context.WithTimeout(ctx, time.Second)
	defer stop()
	all, _, metered, err := store.OwnerSpeech(read, "owner")
	if err != nil || all["2026-12"] != 6 || metered["2026-12"] != 6 {
		t.Fatalf("purge while busy %v %v %v", all, metered, err)
	}
	select {
	case err = <-done:
		t.Fatalf("scan ended before unlock: %v", err)
	default:
	}
	if err = tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if err = <-done; err != nil {
		t.Fatal(err)
	}
	all, _, metered, err = store.OwnerSpeech(ctx, "owner")
	if err != nil || all["2026-12"] != 6 || metered["2026-12"] != 6 {
		t.Fatalf("replay %v %v %v", all, metered, err)
	}
}

// Exercise the actual session binding and v3 fields projected into the scan.
func TestDueScanV3UploadIsNotLive(t *testing.T) {
	for _, start := range []float64{handoverKeyStart, handoverKeyStart + 14*3600} {
		f := newHandoverFixture(t)
		f.admitVendor(session.Modulate)
		ctx := t.Context()
		writer := batchconv.SessionWriter{Docs: f.db.Store, Clock: clock.System{}, Codec: crypt.New(strings.Repeat("a", 32))}
		row := session.Session{UID: "owner", ID: "saved", CaptureStart: handoverKeyStart, CaptureEnd: handoverKeyStart + 10, Revision: 1}
		row.Metadata.Source, row.Metadata.ClientDeviceID, row.Metadata.V3 = "omi", "ios_0123abcd", true
		f.tenant(func(a queue.Admitting) error {
			target, err := writer.Initialize(ctx, a, row)
			if err == nil && (target.Live || target.ID != row.ID) {
				t.Fatalf("unexpected upload target: %+v", target)
			}
			return err
		})
		snap, err := f.db.Raw.Doc("users/owner/conversations/saved").Get(ctx)
		if err != nil || snap.Data()["recording"] != true || snap.Data()["status"] != "completed" || snap.Data()["sync_batch_session_id"] != row.ID {
			t.Fatalf("expected a completed v3 upload: %v", err)
		}
		store := f.gpu.store
		store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.System{}}
		f.exec(`INSERT INTO owner_usage(uid) VALUES ('owner') ON CONFLICT DO NOTHING;
 INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES
 ('owner','monthly:2026-12','2026-12','processing',6);
 UPDATE session_chunks SET state='complete',speech_seconds=6,settled_at=now()-interval '25 hours',
 metadata=metadata||'{"speech_due":true,"free_settled":true,"free_period":"2026-12","free_reserved":10,"client_device_id":"ios_0123abcd"}'`)
		if _, err = f.pool.Exec(ctx, "UPDATE session_chunks SET capture_start_s=$1,capture_end_s=$2", start, start+10); err != nil {
			t.Fatal(err)
		}
		all, _, metered, err := store.OwnerSpeech(ctx, "owner")
		if err != nil || all["2026-12"] != 6 || metered["2026-12"] != 6 {
			t.Fatalf("start %v: published %v metered %v err %v", start, all, metered, err)
		}
	}
}

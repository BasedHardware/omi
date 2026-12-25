package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSummaryRetryAfterFailedCommit(t *testing.T) {
	s, _, pool, q := openSessionHTTPTestStores(t)
	db := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
		VALUES ('owner','sid','cid',1,2,1,1);
		CREATE FUNCTION fail_summary() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN RAISE EXCEPTION 'summary commit failed'; END $$;
		CREATE CONSTRAINT TRIGGER fail_summary AFTER UPDATE ON sessions
		DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.summary_at IS NOT NULL)
		EXECUTE FUNCTION fail_summary()`); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Raw.Doc("users/owner/conversations/cid").Set(ctx, map[string]any{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		calls.Add(1)
		// Finish the named task before the producer can commit summary_at.
		docs, err := db.Raw.Collection("sync_reprocess_outbox").Documents(ctx).GetAll()
		if err != nil || len(docs) != 1 {
			t.Errorf("staged docs=%d err=%v", len(docs), err)
			return
		}
		data := docs[0].Data()
		data["dormant"], data["summary_seen"] = true, true
		data["due_at"], data["dispatch"] = nil, nil
		if _, err := docs[0].Ref.Set(ctx, data); err != nil {
			t.Error(err)
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/sync-jobs/run"
	out := batchfollow.SessionOutbox{Docs: db.Store, Tasks: &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"}}
	out.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	now := time.Now().Add(time.Hour)
	run := func() error {
		return q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			return s.Summarize(ctx, sc.Admitting(), sessionstore.SummaryTarget{UID: sc.Admitting().Tenant(), ID: "sid", Revision: 1}, now, out)
		})
	}
	if err := run(); err == nil || !strings.Contains(err.Error(), "summary commit failed") {
		t.Fatalf("first commit: %v", err)
	}
	if _, err := pool.Exec(ctx, "DROP TRIGGER fail_summary ON sessions"); err != nil {
		t.Fatal(err)
	}
	if err := run(); err != nil {
		t.Fatal(err)
	}
	var marked bool
	if err := pool.QueryRow(ctx, "SELECT summary_at IS NOT NULL FROM sessions WHERE uid='owner'").Scan(&marked); err != nil || !marked || calls.Load() != 1 {
		t.Fatalf("marked=%t calls=%d err=%v", marked, calls.Load(), err)
	}
}

type acceptingWriter struct{ session.ConversationWriter }

func (acceptingWriter) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return nil
}

// A phone can upload the rest of a recording after its first part was summarized.
func TestLateSpeechIsSummarizedAgain(t *testing.T) {
	s, _, pool, q := openSessionHTTPTestStores(t)
	db := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
		VALUES ('owner','sid','cid',1,2,1,1)`); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Raw.Doc("users/owner/conversations/cid").Set(ctx, map[string]any{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	var wakes atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		wakes.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/sync-jobs/run"
	out := batchfollow.SessionOutbox{Docs: db.Store, Tasks: &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"}}
	out.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	idle := time.Now().Add(time.Hour)
	summarizeDue := func(want int32) {
		t.Helper()
		targets, pollErr := s.SummaryTargets(ctx, idle, 5)
		if pollErr != nil {
			t.Fatal(pollErr)
		}
		for _, target := range targets {
			if tenantErr := q.Tenant(ctx, target.UID, func(sc *queue.Scope) error {
				return s.Summarize(ctx, sc.Admitting(), target, idle, out)
			}); tenantErr != nil {
				t.Fatal(tenantErr)
			}
		}
		if wakes.Load() != want {
			t.Fatalf("summary wakes: %d, want %d", wakes.Load(), want)
		}
	}
	summarizeDue(1)
	summarizeDue(1)
	ref := db.Raw.Collection("sync_reprocess_outbox").Doc(fmt.Sprintf("%x", sha256.Sum256([]byte("owner\x00cid"))))
	// Python finished the first notes and settled the row.
	first, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	row := first.Data()
	row["dormant"], row["summary_seen"] = true, true
	if _, err = ref.Set(ctx, row); err != nil {
		t.Fatal(err)
	}
	if _, err = pool.Exec(ctx, `UPDATE sessions SET revision=2,dirty_since=now()-interval '1 hour',last_result_at=now()-interval '1 hour'`); err != nil {
		t.Fatal(err)
	}
	if err = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		return s.Publish(ctx, sc.Admitting(), "sid", idle, acceptingWriter{})
	}); err != nil {
		t.Fatal(err)
	}
	summarizeDue(2)
	summarizeDue(2)
	got, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if data := got.Data(); data["dormant"] != false || data["go_session_revision"] != int64(2) || data["version"] != int64(2) {
		t.Fatalf("outbox row: %v", data)
	}
}

func TestParkedSummaryDrainsEpochOnRetry(t *testing.T) {
	db := docstoretest.Open(t)
	s, _, pool, q := openSessionHTTPTestStores(t)
	ctx := t.Context()
	out := batchfollow.SessionOutbox{Docs: db.Store}
	for name, parked := range map[string]map[string]any{
		"age_flag":   {"age_gate_parked": true},
		"age_reason": {"deferred_reason": "age_gate_72h"},
		"empty":      {"summary_blocked_reason": "empty_output_exhausted"},
		"lifetime":   {"summary_blocked_reason": "empty_output_lifetime_exhausted"},
		"owner":      {"dormant": true, "finalization_owner_parked": true, "go_session_summary": "other"},
		"replay":     {"dormant": true, "go_session_summary": "sid", "go_session_revision": int64(1)},
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1)", name); err != nil {
				t.Fatal(err)
			}
			if _, err := pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
				VALUES ($1,'sid','cid',1,2,1,1)`, name); err != nil {
				t.Fatal(err)
			}
			if _, err := db.Raw.Doc("users/"+name+"/conversations/cid").Set(ctx, map[string]any{"language": "en"}); err != nil {
				t.Fatal(err)
			}
			now := time.Now().Add(time.Hour)
			check := func(want bool) {
				t.Helper()
				if err := q.Tenant(ctx, name, func(sc *queue.Scope) error {
					return s.Summarize(ctx, sc.Admitting(), sessionstore.SummaryTarget{UID: sc.Admitting().Tenant(), ID: "sid", Revision: 1}, now, out)
				}); err != nil {
					t.Fatal(err)
				}
				var marked, retry bool
				if err := pool.QueryRow(ctx, "SELECT summary_at IS NOT NULL, summary_retry_at IS NOT NULL FROM sessions WHERE uid=$1", name).Scan(&marked, &retry); err != nil {
					t.Fatal(err)
				}
				drained, err := s.SealEpoch(ctx, name, 1)
				if err != nil || drained != want || marked != want || retry == want {
					t.Fatalf("marked=%t retry=%t drained=%t want drained=%t err=%v", marked, retry, drained, want, err)
				}
			}
			check(false) // Unconfigured dispatch leaves a staged row and a retry.
			docs, err := db.Raw.Collection("sync_reprocess_outbox").Where("uid", "==", name).Documents(ctx).GetAll()
			if err != nil || len(docs) != 1 {
				t.Fatalf("staged docs=%d err=%v", len(docs), err)
			}
			if _, err := docs[0].Ref.Set(ctx, parked); err != nil {
				t.Fatal(err)
			}
			now = now.Add(time.Minute)
			check(true)
		})
	}
}

func TestSummaryShortQueueRetry(t *testing.T) {
	s, _, pool, q := openSessionHTTPTestStores(t)
	db := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
		VALUES ('owner','sid','cid',1,2,1,1)`); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Raw.Doc("users/owner/conversations/cid").Set(ctx, map[string]any{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/sync-jobs/run"
	const parent = "projects/based-hardware/locations/us-central1/queues/enrichment"
	ref := db.Raw.Collection("sync_reprocess_outbox").Doc(fmt.Sprintf("%x", sha256.Sum256([]byte("owner\x00cid"))))
	if _, err := ref.Set(ctx, map[string]any{
		"uid": "owner", "conversation_id": "cid", "dormant": false,
		"dispatch": map[string]any{"queue": "enrichment", "handler": handler, "audience": handler, "invoker_sa": "tasks@example.org"},
	}); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/v2/"+parent+"/tasks" {
			t.Errorf("unexpected task request: %s %s", r.Method, r.URL.Path)
		}
		if calls.Add(1) == 1 {
			http.Error(w, "unavailable", http.StatusBadRequest)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()
	dispatch := batchfollow.Dispatch{Queue: parent, Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	out, err := openSessionOutbox(ctx, dispatch, batchconv.SessionWriter{Docs: db.Store},
		option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().Add(time.Hour)
	for attempt := range 2 {
		dispatchErr := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			return s.Summarize(ctx, sc.Admitting(), sessionstore.SummaryTarget{UID: sc.Admitting().Tenant(), ID: "sid", Revision: 1}, now, out)
		})
		if (dispatchErr != nil) != (attempt == 0) || int(calls.Load()) != attempt+1 {
			t.Fatalf("attempt=%d calls=%d err=%v", attempt, calls.Load(), dispatchErr)
		}
		var marked, retry bool
		if err := pool.QueryRow(ctx, "SELECT summary_at IS NOT NULL, summary_retry_at IS NOT NULL FROM sessions WHERE uid='owner'").Scan(&marked, &retry); err != nil {
			t.Fatal(err)
		}
		drained, err := s.SealEpoch(ctx, "owner", 1)
		if err != nil || drained != (attempt == 1) || marked != drained || retry == drained {
			t.Fatalf("marked=%t retry=%t drained=%t err=%v", marked, retry, drained, err)
		}
		now = now.Add(time.Minute)
	}
	snap, readErr := ref.Get(ctx)
	if readErr != nil {
		t.Fatal(readErr)
	}
	if name, err := snap.DataAt("dispatch.queue"); err != nil || name != "enrichment" || snap.Data()["go_session_summary"] != "sid" {
		t.Fatalf("expected session on the original short queue, got %v, err=%v", snap.Data(), err)
	}
}

func TestSessionOutboxStoresBareDefaultQueue(t *testing.T) {
	dispatch := batchfollow.Dispatch{Queue: "projects/demo/locations/us-central1/queues/enrichment-fresh"}
	out, err := openSessionOutbox(t.Context(), dispatch, batchconv.SessionWriter{}, option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	if out.Policy.Default.Queue != "enrichment-fresh" || out.Tasks.Project != "demo" || out.Tasks.Location != "us-central1" {
		t.Fatalf("queue=%q project=%q location=%q", out.Policy.Default.Queue, out.Tasks.Project, out.Tasks.Location)
	}
}

func TestSessionOutboxRejectsMalformedQueue(t *testing.T) {
	for _, name := range []string{
		"enrichment",
		"projects//locations/us-central1/queues/enrichment",
		"projects/demo/locations//queues/enrichment",
		"projects/demo/locations/us-central1/queues/",
		"projects/demo/regions/us-central1/queues/enrichment",
		"projects/demo/locations/us-central1/queues/enrichment/extra",
		"projects/demo/locations/us-central1/queues/enrichment/",
	} {
		out, err := openSessionOutbox(t.Context(), batchfollow.Dispatch{Queue: name}, batchconv.SessionWriter{}, option.WithoutAuthentication())
		if !errors.Is(err, batchfollow.ErrConfiguration) || out.Tasks != nil {
			t.Errorf("queue %q: tasks=%v err=%v", name, out.Tasks, err)
		}
	}
}

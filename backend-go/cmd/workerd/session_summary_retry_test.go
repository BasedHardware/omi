package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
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
			return s.Summarize(ctx, sc.Admitting(), "sid", now, out)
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
		"replay":     {"dormant": true, "go_session_summary": "sid"},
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
					return s.Summarize(ctx, sc.Admitting(), "sid", now, out)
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

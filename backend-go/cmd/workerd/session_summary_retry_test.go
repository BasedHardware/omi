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

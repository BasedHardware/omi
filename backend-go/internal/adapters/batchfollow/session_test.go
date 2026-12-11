package batchfollow

import (
	"maps"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionSummaryEnqueuesOnce(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	owner := "summary-owner"
	row := session.Session{ID: "one-session", UID: owner, ConversationID: "conversation"}
	if _, err := db.Raw.Collection("users").Doc(owner).Collection("conversations").Doc(row.ConversationID).Set(ctx, map[string]any{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	outbox := SessionOutbox{Docs: db.Store}
	a := queue.AdmittingForTest(t, owner)
	now := time.Unix(900, 0).UTC()
	for i := range 2 {
		if got, err := outbox.EnqueueSession(ctx, a, row, now.Add(time.Duration(i)*time.Minute)); err != nil || got != session.SummaryUnconfigured {
			t.Fatalf("unconfigured: %v %v", got, err)
		}
	}
	got, err := db.Raw.Collection(outboxCollection).Doc(digest(owner + "\x00" + row.ConversationID)).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := got.Data()
	if data["go_session_summary"] != row.ID || data["language"] != "en" || number(data["due_at"]) != 900 || number(data["version"]) != 1 {
		t.Fatalf("outbox entry: %v", data)
	}
}

func TestSummaryDispatchRequiresConfirmedWake(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{UID: "dispatch", ID: "sid", ConversationID: "cid"}
	a := queue.AdmittingForTest(t, row.UID)
	if _, err := db.Raw.Doc("users/dispatch/conversations/cid").Set(ctx, document{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		switch calls.Add(1) {
		case 1:
			http.Error(w, "unavailable", http.StatusBadRequest)
		case 2:
			w.WriteHeader(http.StatusConflict)
		default:
			if _, err := w.Write([]byte("{}")); err != nil {
				t.Error(err)
			}
		}
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/sync-jobs/run"
	out := SessionOutbox{Docs: db.Store, Tasks: &NamedTasks{Client: client, Project: "test", Location: "region"}}
	check := func(want session.SummaryDisposition, fail bool) {
		t.Helper()
		got, sendErr := out.EnqueueSession(ctx, a, row, time.Unix(900, 0))
		if got != want || (sendErr != nil) != fail {
			t.Fatalf("got %v, %v want %v failure=%t", got, sendErr, want, fail)
		}
	}
	check(session.SummaryUnconfigured, false)
	out.Policy.Default = Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	check(session.SummaryDeferred, true)
	check(session.SummaryAlreadyAccepted, false)
	row.ID = "second"
	check(session.SummaryAccepted, false)
	ref := db.Raw.Collection(outboxCollection).Doc(digest(row.UID + "\x00" + row.ConversationID))
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	active := snap.Data()
	for _, flag := range []string{"age_gate_parked", "dormant"} {
		data := maps.Clone(active)
		data[flag] = true
		if _, err := ref.Set(ctx, data); err != nil {
			t.Fatal(err)
		}
		check(session.SummaryDeferred, false)
	}
	if _, err := ref.Set(ctx, document{"go_session_summary": row.ID, "dormant": true, "summary_seen": true}); err != nil {
		t.Fatal(err)
	}
	check(session.SummaryAlreadyAccepted, false)
	if calls.Load() != 3 {
		t.Fatalf("dispatch attempts: %d", calls.Load())
	}
}

func TestReopenedSummaryClearsExpiry(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{ID: "next", UID: "owner", ConversationID: "conversation"}
	now := time.Unix(900, 0).UTC()
	if _, err := db.Raw.Collection("users").Doc(row.UID).Collection("conversations").Doc(row.ConversationID).Set(ctx, document{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	ref := db.Raw.Collection(outboxCollection).Doc(digest(row.UID + "\x00" + row.ConversationID))
	if _, err := ref.Set(ctx, document{"dormant": true, "expires_at": now.Add(time.Minute), "go_session_summary": "previous"}); err != nil {
		t.Fatal(err)
	}
	outbox := SessionOutbox{Docs: db.Store}
	if got, err := outbox.EnqueueSession(ctx, queue.AdmittingForTest(t, row.UID), row, now); err != nil || got != session.SummaryUnconfigured {
		t.Fatalf("unconfigured: %v %v", got, err)
	}
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := snap.Data()
	if data["go_session_summary"] != row.ID || data["dormant"] != false || data["expires_at"] != nil {
		t.Fatalf("reopened summary still dormant or expiring: %v", data)
	}
}

func TestSummaryReopensPythonSettlement(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	now := time.Now().UTC()
	row := session.Session{UID: "python", ID: "next", ConversationID: "cid"}
	if _, err := db.Raw.Doc("users/python/conversations/cid").Set(ctx, document{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	ref := db.Raw.Collection(outboxCollection).Doc(digest(row.UID + "\x00" + row.ConversationID))
	if _, err := ref.Set(ctx, document{
		"dormant": true, "due_at": nil, "dispatch": nil, "summary_seen": true,
		"expires_at": now.Add(30 * 24 * time.Hour),
	}); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		calls.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/sync-jobs/run"
	out := SessionOutbox{Docs: db.Store, Tasks: &NamedTasks{Client: client, Project: "test", Location: "region"}}
	out.Policy.Default = Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	got, err := out.EnqueueSession(ctx, queue.AdmittingForTest(t, row.UID), row, now)
	if err != nil || got != session.SummaryAccepted || calls.Load() != 1 {
		t.Fatalf("dispatch: %v calls=%d err=%v", got, calls.Load(), err)
	}
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := snap.Data()
	if data["go_session_summary"] != row.ID || data["dormant"] != false || data["expires_at"] != nil {
		t.Fatalf("reopened: %v", data)
	}
}

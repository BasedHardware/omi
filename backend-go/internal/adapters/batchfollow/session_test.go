package batchfollow

import (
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
	doc, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	for _, flag := range []string{"age_gate_parked", "dormant"} {
		data := doc.Data()
		data[flag] = true
		if _, err := ref.Set(ctx, data); err != nil {
			t.Fatal(err)
		}
		check(session.SummaryDeferred, false)
	}
	if calls.Load() != 3 {
		t.Fatalf("dispatch attempts: %d", calls.Load())
	}
}

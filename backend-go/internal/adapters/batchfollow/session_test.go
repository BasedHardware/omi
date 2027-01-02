package batchfollow

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"log/slog"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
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
	outbox := SessionOutbox{Docs: db.Store, MeasureSummary: true}
	a := queuetest.Admitting(t, owner)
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
	if data["go_summary_cohort"] != true || data["go_session_summary"] != row.ID || data["language"] != "en" || number(data["due_at"]) != 900 || number(data["version"]) != 1 {
		t.Fatalf("outbox entry: %v", data)
	}
}

func TestSummaryDispatchRequiresConfirmedWake(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{UID: "dispatch", ID: "sid", ConversationID: "cid"}
	a := queuetest.Admitting(t, row.UID)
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
	for _, fields := range []document{
		{"age_gate_parked": true},
		{"deferred_reason": "age_gate_72h"},
		{"summary_blocked_reason": "empty_output_exhausted"},
		{"summary_blocked_reason": "empty_output_lifetime_exhausted"},
		{"dormant": true},
		{"dormant": true, "finalization_owner_parked": true, "go_session_summary": "other"},
	} {
		data := maps.Clone(active)
		maps.Copy(data, fields)
		if _, err := ref.Set(ctx, data); err != nil {
			t.Fatal(err)
		}
		check(session.SummaryParked, false)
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
	if got, err := outbox.EnqueueSession(ctx, queuetest.Admitting(t, row.UID), row, now); err != nil || got != session.SummaryUnconfigured {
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
	got, err := out.EnqueueSession(ctx, queuetest.Admitting(t, row.UID), row, now)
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

func TestSummaryWakeRepairKeepsSessionToken(t *testing.T) {
	rowID := digest("owner\x00cid")
	token := digest("session\x00sid\x00" + rowID)[:32]
	row := document{"task_token": token, "due_at": 900}
	first, err := summaryWake(row, rowID)
	if err != nil || first.Name != "sr-"+rowID+"-"+token {
		t.Fatalf("original wake: %v %v", first, err)
	}
	row["wake_generation"] = int64(1)
	repair, err := summaryWake(row, rowID)
	if err != nil || repair.Token != first.Token || repair.Name != first.Name+"-repair-1" {
		t.Fatalf("repair wake: %v %v", repair, err)
	}
}

func TestSummaryReplayConfirmsRotatedWake(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{UID: "rotated", ID: "sid", ConversationID: "cid"}
	a := queuetest.Admitting(t, row.UID)
	if _, err := db.Raw.Doc("users/rotated/conversations/cid").Set(ctx, document{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	rowID := digest(row.UID + "\x00" + row.ConversationID)
	ref := db.Raw.Collection(outboxCollection).Doc(rowID)
	const handler = "https://example.org/v2/sync-jobs/run"
	binding := Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	data := document{"go_session_summary": row.ID, "dispatch": binding.fields(), "due_at": 900, "wake_generation": 2}
	if _, err := ref.Set(ctx, data); err != nil {
		t.Fatal(err)
	}
	out := SessionOutbox{Docs: db.Store}
	now := time.Unix(900, 0)
	if got, err := out.EnqueueSession(ctx, a, row, now); err == nil || got != session.SummaryDeferred {
		t.Fatalf("missing token: %v %v", got, err)
	}
	data["task_token"] = "rotated"
	written, writeErr := ref.Set(ctx, data)
	if writeErr != nil {
		t.Fatal(writeErr)
	}
	if got, err := out.EnqueueSession(ctx, a, row, now); err != nil || got != session.SummaryUnconfigured {
		t.Fatalf("unconfigured: %v %v", got, err)
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var request cloudtasks.CreateTaskRequest
		if err := json.NewDecoder(r.Body).Decode(&request); err != nil || request.Task == nil || request.Task.HttpRequest == nil {
			t.Errorf("bad wake: %v", err)
			return
		}
		body, err := base64.StdEncoding.DecodeString(request.Task.HttpRequest.Body)
		var payload taskPayload
		if err != nil || json.Unmarshal(body, &payload) != nil || payload.Token != "rotated" ||
			!strings.HasSuffix(request.Task.Name, "/tasks/sr-"+rowID+"-rotated-repair-2") {
			t.Errorf("wrong wake: %s %s", request.Task.Name, body)
		}
		if calls.Add(1) == 1 {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		w.WriteHeader(http.StatusConflict)
	}))
	defer server.Close()
	client, clientErr := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if clientErr != nil {
		t.Fatal(clientErr)
	}
	out.Tasks = &NamedTasks{Client: client, Project: "test", Location: "region"}
	if got, err := out.EnqueueSession(ctx, a, row, now); err == nil || got != session.SummaryDeferred {
		t.Fatalf("failed wake: %v %v", got, err)
	}
	if got, err := out.EnqueueSession(ctx, a, row, now); err != nil || got != session.SummaryAlreadyAccepted {
		t.Fatalf("confirmed wake: %v %v", got, err)
	}
	snap, err := ref.Get(ctx)
	if err != nil || !snap.UpdateTime.Equal(written.UpdateTime) || calls.Load() != 2 {
		t.Fatalf("replay mutated outbox or wrong call count: calls=%d err=%v", calls.Load(), err)
	}
}

func TestSummaryReplayDeniedOnPromotedQueue(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{UID: "promoted", ID: "sid", ConversationID: "cid"}
	if _, err := db.Raw.Doc("users/promoted/conversations/cid").Set(ctx, document{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/enrichment/run"
	const parent = "projects/test/locations/region/queues/"
	binding := Dispatch{Queue: "enrichment-fresh", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	rowID := digest(row.UID + "\x00" + row.ConversationID)
	ref := db.Raw.Collection(outboxCollection).Doc(rowID)
	data := document{"go_session_summary": row.ID, "dispatch": binding.fields(), "due_at": 900,
		"task_token": "rotated", "wake_generation": 2, "version": 7, "lease_until": 960}
	written, err := ref.Set(ctx, data)
	if err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		attempt := calls.Add(1)
		queue := "enrichment-fresh"
		if attempt%2 == 0 {
			queue = "enrichment"
		}
		var request cloudtasks.CreateTaskRequest
		if json.NewDecoder(r.Body).Decode(&request) != nil || request.Task == nil ||
			request.Task.Name != parent+queue+"/tasks/sr-"+rowID+"-rotated-repair-2" ||
			request.Task.ScheduleTime != "1970-01-01T00:15:00Z" {
			t.Error("recovery changed wake identity or schedule")
		}
		if attempt < 4 {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		w.WriteHeader(http.StatusConflict)
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	out := SessionOutbox{Docs: db.Store, Tasks: &NamedTasks{Client: client, Project: "test", Location: "region"}}
	out.Policy.Default = binding
	out.Policy.Default.Queue = parent + "enrichment"
	a := queuetest.Admitting(t, row.UID)
	if got, sendErr := out.EnqueueSession(ctx, a, row, time.Unix(900, 0)); sendErr == nil || got != session.SummaryDeferred {
		t.Fatalf("unconfirmed wake: %v %v", got, sendErr)
	}
	if got, sendErr := out.EnqueueSession(ctx, a, row, time.Unix(960, 0)); sendErr != nil || got != session.SummaryAlreadyAccepted {
		t.Fatalf("confirmed wake: %v %v", got, sendErr)
	}
	snap, err := ref.Get(ctx)
	if err != nil || !snap.UpdateTime.Equal(written.UpdateTime) || calls.Load() != 4 {
		t.Fatalf("outbox changed or unexpected attempts: %d %v", calls.Load(), err)
	}
}

func TestSummaryDeletionFence(t *testing.T) {
	var logs bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&logs, nil)))
	defer slog.SetDefault(previous)
	db := docstoretest.Open(t)
	row := session.Session{UID: "owner", ID: "session", ConversationID: "conversation"}
	out := SessionOutbox{Docs: db.Store}
	a := queuetest.Admitting(t, row.UID)
	db.Mark(t, row.UID, map[string]any{"wipe_status": "pending"})
	for _, tc := range []struct {
		kind session.Kind
		want error
	}{
		{"", docstore.ErrOwnerDeleting},
		{session.ExternalUpload, docstore.ErrOwnerDeleting},
		{session.WAL, session.ErrDeleted},
		{session.NativeRecord, session.ErrDeleted},
	} {
		logs.Reset()
		row.Kind = tc.kind
		got, err := out.EnqueueSession(t.Context(), a, row, time.Unix(900, 0))
		if blocked := strings.Contains(logs.String(), `"cause":"account_deletion"`); blocked != (tc.want == docstore.ErrOwnerDeleting) || strings.Contains(logs.String(), row.UID) || strings.Contains(logs.String(), row.ConversationID) {
			t.Fatalf("unexpected deletion log for %q: %s", tc.kind, logs.String())
		}
		if got != session.SummaryDeferred || !errors.Is(err, tc.want) {
			t.Fatalf("kind %q: %v, %v", tc.kind, got, err)
		}
	}
	if db.Exists(t, outboxCollection+"/"+digest(row.UID+"\x00"+row.ConversationID)) {
		t.Fatal("owner fence allowed an outbox write")
	}
	db.Mark(t, row.UID, map[string]any{"wipe_status": "cancelled"})
	row.Kind = session.ExternalUpload
	if _, err := out.EnqueueSession(t.Context(), a, row, time.Unix(960, 0)); !errors.Is(err, session.ErrDeleted) {
		t.Fatalf("missing conversation must still retire the session: %v", err)
	}
}

func TestV3SourceIsWokenNotSummarized(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{UID: "v3", ID: "sid", ConversationID: "sid", Revision: 4}
	a := queuetest.Admitting(t, row.UID)
	var paths, names []string
	var bodies []taskPayload
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var sent cloudtasks.CreateTaskRequest
		if err := json.NewDecoder(r.Body).Decode(&sent); err != nil {
			t.Error(err)
		}
		raw, err := base64.StdEncoding.DecodeString(sent.Task.HttpRequest.Body)
		var body taskPayload
		if err != nil || json.Unmarshal(raw, &body) != nil {
			t.Errorf("body %s: %v", raw, err)
		}
		paths, bodies = append(paths, r.URL.Path), append(bodies, body)
		names = append(names, sent.Task.Name[strings.LastIndex(sent.Task.Name, "/")+1:])
		if _, err := w.Write([]byte("{}")); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/enrichment/run"
	out := SessionOutbox{Docs: db.Store, Tasks: &NamedTasks{Client: client, Project: "test", Location: "region"}}
	if err = out.WakeV3(ctx, a, row); !errors.Is(err, ErrConfiguration) {
		t.Fatalf("unconfigured wake: %v", err)
	}
	out.Policy.Default = Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	if err = out.WakeV3(ctx, a, row); err != nil {
		t.Fatal(err)
	}
	if want := (taskPayload{Kind: "v3_wake", UID: "v3", Conversation: "sid"}); len(bodies) != 1 || bodies[0] != want ||
		!strings.Contains(paths[0], "/queues/queue/") || !strings.HasPrefix(names[0], "v3-") || !strings.HasSuffix(names[0], "-4") {
		t.Fatalf("wake: %v %v %v", paths, names, bodies)
	}

	for _, at := range []int64{1000, 1300} {
		if err = out.ChaseCard(ctx, a, row.ConversationID, time.Unix(at, 0)); err != nil {
			t.Fatal(err)
		}
	}
	if len(bodies) != 3 || bodies[1].Kind != "v3_chase" || names[1] == names[2] || names[1] == names[0] {
		t.Fatal("dropped wake was deduplicated")
	}
	conversation := db.Raw.Doc("users/v3/conversations/sid")
	for name, tc := range map[string]struct {
		landed any
		want   session.SummaryDisposition
	}{
		"published by this worker":   {landed: time.Unix(900, 0), want: session.SummaryAlreadyAccepted},
		"published by an old worker": {want: session.SummaryAccepted},
	} {
		if _, err = conversation.Set(ctx, document{"language": "en", "recording": true, "v3_speech_landed_at": tc.landed}); err != nil {
			t.Fatal(err)
		}
		if got, sendErr := out.EnqueueSession(ctx, a, row, time.Unix(900, 0)); sendErr != nil || got != tc.want {
			t.Fatalf("%s: %v %v, want %v", name, got, sendErr, tc.want)
		}
	}
}

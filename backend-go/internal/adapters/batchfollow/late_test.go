package batchfollow

import (
	"bytes"
	"encoding/json"
	"fmt"
	"log/slog"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// lateBench is a conversation whose first notes request finished.
type lateBench struct {
	t      *testing.T
	a      queue.Admitting
	out    SessionOutbox
	row    session.Session
	now    time.Time
	db     docstoretest.Bench
	card   string
	outbox string
	wakes  map[string]int
}

func newLateBench(t *testing.T) *lateBench {
	t.Helper()
	db := docstoretest.Open(t)
	b := &lateBench{t: t, db: db, card: "users/late/conversations/cid", now: time.Unix(1_000_000, 0).UTC(), wakes: map[string]int{},
		row: session.Session{UID: "late", ID: "sid", ConversationID: "cid", Kind: session.ExternalUpload, Revision: 1, Flushed: 1}}
	b.a = queuetest.Admitting(t, b.row.UID)
	b.row.LastResultAt = b.now
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var sent cloudtasks.CreateTaskRequest
		if err := json.NewDecoder(r.Body).Decode(&sent); err != nil {
			t.Error(err)
			return
		}
		b.wakes[sent.Task.Name]++
		if b.wakes[sent.Task.Name] > 1 {
			w.WriteHeader(http.StatusConflict)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	t.Cleanup(server.Close)
	client, err := cloudtasks.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/enrichment/run"
	b.out = SessionOutbox{Docs: db.Store, Tasks: &NamedTasks{Client: client, Project: "test", Location: "region"}}
	b.out.Policy.Default = Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	b.outbox = outboxCollection + "/" + digest(b.row.UID+"\x00"+b.row.ConversationID)
	b.set(b.card, document{"language": "en", "finished_at": b.now.Add(-time.Hour), "structured": document{"title": "Notes"}})
	b.enqueue(session.SummaryAccepted)
	b.finish(nil)
	return b
}

func (b *lateBench) set(path string, data document) {
	b.t.Helper()
	if _, err := b.db.Raw.Doc(path).Set(b.t.Context(), data); err != nil {
		b.t.Fatal(err)
	}
}

func (b *lateBench) merge(path string, data document) {
	b.t.Helper()
	next := b.get(path)
	maps.Copy(next, data)
	b.set(path, next)
}

func (b *lateBench) get(path string) document {
	b.t.Helper()
	snap, err := b.db.Raw.Doc(path).Get(b.t.Context())
	if err != nil {
		b.t.Fatal(err)
	}
	return snap.Data()
}

func (b *lateBench) enqueue(want session.SummaryDisposition) {
	b.t.Helper()
	if got, err := b.out.EnqueueSession(b.t.Context(), b.a, b.row, b.now); err != nil || got != want {
		b.t.Fatalf("enqueue: %v %v, want %v", got, err, want)
	}
}

// finish settles the open request as Python's consumer does after it stored notes.
func (b *lateBench) finish(more document) {
	b.t.Helper()
	b.merge(b.outbox, document{"dormant": true, "summary_seen": true, "due_at": nil, "dispatch": nil, "owner": nil, "lease_until": 0})
	b.merge(b.outbox, more)
}

// words publishes more words after the notes were requested, as SQL reports them.
func (b *lateBench) words() {
	b.row.Revision++
	b.row.Flushed, b.row.SummaryReopened = b.row.Revision, true
	b.now = b.now.Add(20 * time.Minute)
	b.row.LastResultAt = b.now.Add(-10 * time.Minute)
}

func TestLateRequestIsOneNewObligation(t *testing.T) {
	b := newLateBench(t)
	first := b.get(b.outbox)
	b.words()
	b.enqueue(session.SummaryAccepted)
	row := b.get(b.outbox)
	if row["dormant"] != false || row["go_session_revision"] != int64(2) || row["task_token"] == first["task_token"] ||
		number(row["version"]) != number(first["version"])+1 || number(row["due_at"]) != epochSeconds(b.now) ||
		number(row["first_pending_at"]) != epochSeconds(b.now) || row["dispatch"] == nil || row["summary_seen"] != true || len(b.wakes) != 2 {
		t.Fatalf("late obligation: %v, %d wakes", row, len(b.wakes))
	}
	if late := field[document](row, "go_late"); late["tasks"] != "new" || late["quiet"] != false || late["version"] != row["version"] {
		t.Fatalf("late marks: %v", late)
	}
	// SQL lost its receipt: the open request is confirmed, and the finished one is not repeated.
	b.enqueue(session.SummaryAlreadyAccepted)
	b.finish(nil)
	b.enqueue(session.SummaryAlreadyAccepted)
	if len(b.wakes) != 2 || number(b.get(b.outbox)["version"]) != number(row["version"]) {
		t.Fatalf("replay asked again: %v", b.wakes)
	}
	// More words than the lost receipt covered are a new request, still marked late.
	b.row.SummaryReopened = false
	b.row.Revision++
	b.enqueue(session.SummaryAccepted)
	if field[document](b.get(b.outbox), "go_late")["tasks"] == nil || len(b.wakes) != 3 {
		t.Fatal("request after a lost receipt is not marked late")
	}
}

func TestLateRequestRemembersTheEarlierNotes(t *testing.T) {
	for name, tc := range map[string]struct {
		card  document
		ended time.Duration
		tasks string
		quiet bool
	}{
		"no tasks":        {card: document{}, ended: 23 * time.Hour, tasks: "new"},
		"listed tasks":    {card: document{"structured": document{"action_items": []any{document{"description": "x"}}}}, ended: time.Hour, tasks: "keep"},
		"refresh receipt": {card: document{"action_item_refresh": document{"generation": 0}}, ended: time.Hour, tasks: "keep"},
		"owner edit":      {card: document{"user_action_items_revision": 1}, ended: time.Hour, tasks: "keep"},
		"day-old end":     {card: document{}, ended: 25 * time.Hour, tasks: "new", quiet: true},
	} {
		t.Run(name, func(t *testing.T) {
			b := newLateBench(t)
			b.words()
			b.merge(b.card, tc.card)
			b.merge(b.card, document{"finished_at": b.row.LastResultAt.Add(-tc.ended)})
			b.now = b.now.Add(48 * time.Hour) // A slow request does not make the words older.
			b.enqueue(session.SummaryAccepted)
			if late := field[document](b.get(b.outbox), "go_late"); late["tasks"] != tc.tasks || late["quiet"] != tc.quiet {
				t.Fatalf("marks: %v", late)
			}
			// The rebuild stores new notes. A retry of the same request keeps the answers.
			b.merge(b.card, document{"structured": document{"action_items": []any{document{"description": "y"}}}})
			b.enqueue(session.SummaryAlreadyAccepted)
			if late := field[document](b.get(b.outbox), "go_late"); late["tasks"] != tc.tasks {
				t.Fatalf("retry changed the answer: %v", late)
			}
		})
	}
}

func TestOnlyFinishedNotesMakeAnExtraRun(t *testing.T) {
	for name, tc := range map[string]struct {
		card  document
		extra bool
	}{
		"title only":      {card: document{"structured": document{"title": "Clip", "overview": " "}, "summary_output_present": false}},
		"overview":        {card: document{"structured": document{"overview": "Notes."}}, extra: true},
		"output recorded": {card: document{"summary_output_present": true}, extra: true},
		"finished once":   {card: document{"summary_completed_at": 5.0}, extra: true},
	} {
		t.Run(name, func(t *testing.T) {
			b := newLateBench(t)
			b.merge(b.card, tc.card)
			b.words()
			b.enqueue(session.SummaryAccepted)
			if late := field[document](b.get(b.outbox), "go_late"); late["extra"] != tc.extra {
				t.Fatalf("marks: %v", late)
			}
		})
	}
}

// Python holds a run past its daily limit until the next day. Later words change nothing.
func TestWordsJoinARunThatWaitsForTheNextDay(t *testing.T) {
	b := newLateBench(t)
	b.words()
	b.enqueue(session.SummaryAccepted)
	wait := func() document {
		row := b.get(b.outbox)
		late := maps.Clone(field[document](row, "go_late"))
		late["waiting"] = true
		b.merge(b.outbox, document{"go_late": late, "due_at": epochSeconds(b.now.Add(24 * time.Hour)), "task_token": strings.Repeat("a", 32)})
		return b.get(b.outbox)
	}
	waiting := wait()
	b.enqueue(session.SummaryAlreadyAccepted) // SQL lost the receipt of the request that waits.
	b.words()
	wakes := len(b.wakes)
	for range 2 {
		b.enqueue(session.SummaryParked)
	}
	if row := b.get(b.outbox); !maps.EqualFunc(row, waiting, func(x, y any) bool { return fmt.Sprint(x) == fmt.Sprint(y) }) || len(b.wakes) != wakes {
		t.Fatalf("the waiting run changed: %v", row)
	}
	// It ran, or Python joined it: the words need a request of their own again.
	b.finish(nil)
	b.enqueue(session.SummaryAccepted)
	wait()
	b.merge(b.outbox, document{"version": number(b.get(b.outbox)["version"]) + 1})
	b.words()
	b.enqueue(session.SummaryAccepted)
}

func TestLateRequestThatJoinsAnOpenOneIsNotAlone(t *testing.T) {
	b := newLateBench(t)
	b.words()
	b.enqueue(session.SummaryAccepted)
	b.words()
	b.enqueue(session.SummaryAccepted)
	if row := b.get(b.outbox); field[document](row, "go_late")["version"] != row["version"] {
		t.Fatalf("two late requests in a row: %v", row["go_late"])
	}
	b.merge(b.outbox, document{"version": number(b.get(b.outbox)["version"]) + 1}) // Python sync joined.
	b.words()
	b.enqueue(session.SummaryAccepted)
	if late := field[document](b.get(b.outbox), "go_late"); late["version"] != nil || late["tasks"] != "new" {
		t.Fatalf("joined request: %v", late)
	}
	// A different session's first request is not a late rebuild.
	b.finish(nil)
	b.row = session.Session{UID: "late", ID: "other", ConversationID: "cid", Kind: session.ExternalUpload, Revision: 1, Flushed: 1}
	b.enqueue(session.SummaryAccepted)
	if b.get(b.outbox)["go_late"] != nil {
		t.Fatal("first request inherited the late marks")
	}
}

// A row from an older worker has no revision: only SQL knows whether words followed it.
func TestOlderWorkerRowIsLateOnlyWhenSQLReopened(t *testing.T) {
	b := newLateBench(t)
	old := b.get(b.outbox)
	delete(old, "go_session_revision")
	b.set(b.outbox, old)
	b.row.Revision, b.row.Flushed = 5, 5
	b.enqueue(session.SummaryAlreadyAccepted)
	if len(b.wakes) != 1 {
		t.Fatal("deploy repeated a finished request")
	}
	b.words()
	b.enqueue(session.SummaryAccepted)
	if row := b.get(b.outbox); row["go_session_revision"] != int64(6) || row["go_late"] == nil {
		t.Fatalf("late words after the deploy: %v", row)
	}
	// An older worker staged its request without a queue binding; it still gets one.
	delete(old, "dispatch")
	old["dormant"] = false
	b.set(b.outbox, old)
	b.row.SummaryReopened = false
	b.enqueue(session.SummaryAlreadyAccepted)
	if b.get(b.outbox)["dispatch"] == nil {
		t.Fatal("older request left without a queue")
	}
}

func TestLateWordsLeaveHiddenAndLockedConversations(t *testing.T) {
	for name, card := range map[string]document{
		"discarded": {"discarded": true},
		"review":    {"sync_relevance": "review"},
		"locked":    {"is_locked": true},
	} {
		t.Run(name, func(t *testing.T) {
			var logs bytes.Buffer
			previous := slog.Default()
			slog.SetDefault(slog.New(slog.NewJSONHandler(&logs, nil)))
			defer slog.SetDefault(previous)
			b := newLateBench(t)
			b.words()
			b.merge(b.card, card)
			before := b.get(b.outbox)
			b.enqueue(session.SummaryParked)
			if after := b.get(b.outbox); after["dormant"] != true || after["version"] != before["version"] || len(b.wakes) != 1 {
				t.Fatalf("asked anyway: %v", after)
			}
			cause := "discarded"
			if name == "locked" {
				cause = name
			}
			if strings.Count(logs.String(), `"cause":"`+cause+`"`) != 1 || strings.Contains(logs.String(), "cid") {
				t.Fatalf("log: %s", logs.String())
			}
		})
	}
	// SQL lost the receipt of the earlier request, so only the row says that notes were asked for.
	b := newLateBench(t)
	b.words()
	b.row.SummaryReopened = false
	b.merge(b.card, document{"discarded": true})
	b.enqueue(session.SummaryParked)
	if len(b.wakes) != 1 {
		t.Fatal("a lost receipt reopened a hidden conversation")
	}
	// A kept review row is visible, so it gets its late words.
	b = newLateBench(t)
	b.words()
	b.merge(b.card, document{"sync_relevance": "review", "sync_relevance_user_kept": true})
	b.enqueue(session.SummaryAccepted)
}

func TestAgeGateReopensForNewWordsOnly(t *testing.T) {
	for _, park := range []document{
		{"age_gate_parked": true, "deferred_reason": "age_gate_72h", "deferred_since": 5.0},
		{"deferred_reason": "age_gate_72h"},
	} {
		b := newLateBench(t)
		b.words()
		b.enqueue(session.SummaryAccepted)
		b.finish(park) // Python parked the request at its claim.
		b.merge(b.outbox, document{"summary_seen": false})
		b.enqueue(session.SummaryParked)
		b.row.SummaryReopened = false
		b.enqueue(session.SummaryParked)
		if b.get(b.outbox)["age_gate_reopened_at"] != nil {
			t.Fatal("replay opened a new age window")
		}
		b.words()
		b.enqueue(session.SummaryAccepted)
		row := b.get(b.outbox)
		if row["age_gate_parked"] != nil || row["deferred_reason"] != nil || row["deferred_since"] != nil || row["dormant"] != false ||
			number(row["age_gate_reopened_at"]) != epochSeconds(b.row.LastResultAt) {
			t.Fatalf("reopened: %v", row)
		}
	}
}

func TestAnotherSessionsFirstRequestLeavesTheAgePark(t *testing.T) {
	b := newLateBench(t)
	b.finish(document{"age_gate_parked": true, "deferred_reason": "age_gate_72h", "summary_seen": false})
	b.row.ID = "other"
	b.enqueue(session.SummaryParked)
	if b.get(b.outbox)["age_gate_reopened_at"] != nil {
		t.Fatal("a first request opened the park")
	}
}

func TestEmptyNotesReopenOncePerGrantedBudget(t *testing.T) {
	b := newLateBench(t)
	block := func(reason string) {
		b.finish(document{"summary_blocked_reason": reason, "summary_empty_failures": 3, "summary_seen": false})
	}
	for rearms := 1; rearms <= 2; rearms++ {
		block("empty_output_exhausted")
		b.words()
		b.merge(b.card, document{"summary_blocked_reason": "empty_output_exhausted"})
		b.enqueue(session.SummaryParked) // The content write granted nothing.
		b.merge(b.card, document{"summary_empty_rearms": rearms})
		b.enqueue(session.SummaryParked) // It granted a budget, and that one is used up, too.
		b.merge(b.card, document{"summary_blocked_reason": nil, "summary_empty_rearms": rearms})
		b.enqueue(session.SummaryAccepted)
		if row := b.get(b.outbox); row["summary_blocked_reason"] != nil || number(row["summary_empty_failures"]) != 0 {
			t.Fatalf("budget %d: %v", rearms, row)
		}
	}
	// A third budget needs a third grant, which the content write never makes.
	block("empty_output_exhausted")
	b.words()
	b.enqueue(session.SummaryParked)
	block("empty_output_lifetime_exhausted")
	b.merge(b.card, document{"summary_blocked_reason": nil, "summary_empty_rearms": 3})
	b.enqueue(session.SummaryParked)
}

func TestLateWordsRespectOtherOwners(t *testing.T) {
	b := newLateBench(t)
	b.words()
	b.finish(document{"finalization_owner_parked": true})
	b.enqueue(session.SummaryParked)

	b = newLateBench(t)
	b.words()
	b.row.ConversationID = b.row.ID
	card := "users/late/conversations/" + b.row.ID
	b.set(card, document{"language": "en", "recording": true, "v3_speech_landed_at": b.now, "discarded": true})
	b.enqueue(session.SummaryAlreadyAccepted)
	if len(b.wakes) != 1 {
		t.Fatal("v3 source was summarized here")
	}

	// The native writer replaces tasks, so a late rebuild never takes it.
	b = newLateBench(t)
	b.out.Admit = func(string) bool { return true }
	b.out.Submit = func(session.Session, string, int64) error { t.Error("late rebuild took the native route"); return nil }
	b.words()
	b.enqueue(session.SummaryAccepted)
}

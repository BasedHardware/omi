package main

import (
	"net/http"
	"net/http/httptest"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// notesQueue answers the summary poll's wakes and finishes each request as Python does.
type notesQueue struct {
	*recordFixture
	out   batchfollow.SessionOutbox
	wakes atomic.Int32
}

func openNotesQueue(f *recordFixture) *notesQueue {
	q := &notesQueue{recordFixture: f}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		q.wakes.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	f.t.Cleanup(server.Close)
	client, err := cloudtasks.NewService(f.t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		f.t.Fatal(err)
	}
	const handler = "https://example.org/v2/enrichment/run"
	q.out = batchfollow.SessionOutbox{Docs: f.db.Store, Tasks: &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"}}
	q.out.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	return q
}

func (q *notesQueue) poll(after time.Duration) error {
	q.t.Helper()
	at := time.Now().Add(after)
	targets, err := q.store.SummaryTargets(q.t.Context(), at, 10)
	if err != nil {
		q.t.Fatal(err)
	}
	for _, target := range targets {
		if err = q.queue.Tenant(q.t.Context(), q.uid, func(sc *queue.Scope) error {
			return q.store.Summarize(q.t.Context(), sc.Admitting(), target, at, q.out)
		}); err != nil {
			return err
		}
	}
	return nil
}

func (q *notesQueue) row() map[string]any {
	q.t.Helper()
	docs, err := q.db.Raw.Collection("sync_reprocess_outbox").Documents(q.t.Context()).GetAll()
	if err != nil || len(docs) != 1 {
		q.t.Fatalf("outbox has %d rows: %v", len(docs), err)
	}
	return docs[0].Data()
}

// finish stores what Python leaves after it ran the request.
func (q *notesQueue) finish() {
	q.t.Helper()
	docs, err := q.db.Raw.Collection("sync_reprocess_outbox").Documents(q.t.Context()).GetAll()
	if err != nil || len(docs) != 1 {
		q.t.Fatalf("outbox has %d rows: %v", len(docs), err)
	}
	data := docs[0].Data()
	data["dormant"], data["summary_seen"], data["due_at"], data["dispatch"] = true, true, nil, nil
	if _, err = docs[0].Ref.Set(q.t.Context(), data); err != nil {
		q.t.Fatal(err)
	}
}

// finishedNotes has notes for its first words, then gains more words that are not published yet.
func finishedNotes(t *testing.T, card map[string]any) *notesQueue {
	t.Helper()
	var q *notesQueue
	lateWords(t, func(f *recordFixture) {
		q = openNotesQueue(f)
		if err := q.poll(time.Hour); err != nil {
			t.Fatal(err)
		}
		if q.wakes.Load() != 1 {
			t.Fatalf("first notes asked %d times", q.wakes.Load())
		}
		q.finish()
		f.edit(f.sid, card)
	})
	return q
}

func TestLateWordsReachTheNotes(t *testing.T) {
	t.Parallel()
	for name, card := range map[string]map[string]any{
		"finished notes":        {"structured": map[string]any{"title": "Notes", "overview": "Text."}, "summary_output_present": true},
		"title-only short clip": {"structured": map[string]any{"title": "Clip", "title_provenance": "server_minimum"}, "summary_title_provenance": "server_minimum", "summary_due_at": nil},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			q := finishedNotes(t, card)
			if err := q.publishExternal(q.runtime.writer); err != nil {
				t.Fatal(err)
			}
			// publishExternal runs an hour ahead, and the quiet period follows it.
			if err := q.poll(time.Hour + 9*time.Minute); err != nil || q.wakes.Load() != 1 {
				t.Fatalf("asked inside the quiet period: %d %v", q.wakes.Load(), err)
			}
			for range 2 {
				if err := q.poll(time.Hour + 11*time.Minute); err != nil {
					t.Fatal(err)
				}
			}
			row := q.row()
			if q.wakes.Load() != 2 || row["dormant"] != false || row["go_session_revision"] != int64(2) || row["go_late"] == nil {
				t.Fatalf("%d wakes, row %v", q.wakes.Load(), row)
			}
			if q.words(q.sid) != 2 {
				t.Fatal("late words are not in the transcript once")
			}
		})
	}
}

func TestSilenceAndRepeatedSettlementAskNothing(t *testing.T) {
	t.Parallel()
	q := finishedNotes(t, nil)
	if err := q.publishExternal(q.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if err := q.poll(2 * time.Hour); err != nil || q.wakes.Load() != 2 {
		t.Fatalf("late words asked %d times: %v", q.wakes.Load()-1, err)
	}
	q.finish()
	settle := func(key session.IdempotencyKey, token string, result session.Result) bool {
		t.Helper()
		var changed bool
		q.scope(func(a queue.Admitting) (err error) {
			changed, err = q.store.Settle(t.Context(), a, key, token, result)
			return err
		})
		return changed
	}
	wire := recordAdmission(q.audio, sessionRecordWire{})
	wire.Chunks[0].Meta.ConversationID, wire.Chunks[0].Meta.ClientDeviceID = "recording", "ios_01234567"
	wire.Chunks[0].Capture = recordCapture + 14
	if code := q.post(q.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	leases, err := q.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute)
	if err != nil || len(leases) != 1 || leases[0].Chunk.SessionID != q.sid {
		t.Fatalf("claim: %+v %v", leases, err)
	}
	held := leases[0]
	q.scope(func(a queue.Admitting) error {
		_, authErr := q.store.Authorize(t.Context(), a, held.Chunk.Key, held.Reservation())
		return authErr
	})
	if !settle(held.Chunk.Key, held.Reservation(), session.Result{Paid: true}) {
		t.Fatal("silence was not settled")
	}
	if settle(held.Chunk.Key, held.Reservation(), session.Result{Paid: true}) {
		t.Fatal("repeated settlement changed the chunk")
	}
	q.publishTwice()
	if err = q.poll(5 * time.Hour); err != nil || q.wakes.Load() != 2 || q.words(q.sid) != 2 {
		t.Fatalf("silence asked for notes: %d wakes, %v", q.wakes.Load(), err)
	}
}

func TestCrashAfterTheLateRequestAsksOnce(t *testing.T) {
	t.Parallel()
	q := finishedNotes(t, nil)
	if err := q.publishExternal(q.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if _, err := q.pool.Exec(t.Context(), `CREATE FUNCTION fail_summary() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN RAISE EXCEPTION 'summary commit failed'; END $$;
		CREATE CONSTRAINT TRIGGER fail_summary AFTER UPDATE ON sessions
		DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.summary_at IS NOT NULL) EXECUTE FUNCTION fail_summary()`); err != nil {
		t.Fatal(err)
	}
	if err := q.poll(2 * time.Hour); err == nil {
		t.Fatal("commit did not fail")
	}
	version := q.row()["version"]
	q.finish() // Python ran the request before SQL could record it.
	if _, err := q.pool.Exec(t.Context(), "DROP TRIGGER fail_summary ON sessions"); err != nil {
		t.Fatal(err)
	}
	if err := q.poll(3 * time.Hour); err != nil {
		t.Fatal(err)
	}
	if row := q.row(); q.wakes.Load() != 2 || row["version"] != version || row["dormant"] != true {
		t.Fatalf("asked again after the crash: %d wakes, %v", q.wakes.Load(), row)
	}
	if n := q.count("SELECT count(*) FROM sessions WHERE summary_at IS NOT NULL"); n != 1 {
		t.Fatal("receipt was not recorded")
	}
}

func TestRefusedLateWordsAskOnlyForTheirOwnConversation(t *testing.T) {
	t.Parallel()
	q := finishedNotes(t, map[string]any{"user_title": "Mine"})
	first := q.sid
	if err := q.publishExternal(q.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if n := q.count("SELECT count(*) FROM sessions WHERE session_id='" + first + "' AND summary_at IS NOT NULL AND summary_disposition IS NULL"); n != 1 {
		t.Fatal("refused words reopened the renamed conversation")
	}
	if targets, err := q.store.SummaryTargets(t.Context(), time.Now().Add(3*time.Hour), 10); err != nil ||
		slices.ContainsFunc(targets, func(target sessionstore.SummaryTarget) bool { return target.ID == first }) {
		t.Fatalf("targets: %v %v", targets, err)
	}
}

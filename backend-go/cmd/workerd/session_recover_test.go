package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"log/slog"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// failAsOldWorker leaves what a worker without retries wrote for a failed vendor
// send or a lost GPU worker, and for the paid call it counted against the owner.
func (f *handoverFixture) failAsOldWorker(route session.Route) {
	f.t.Helper()
	if route == session.GPU {
		f.admit()
		f.claimGPU(nil)
	} else {
		f.admitVendor(route)
		f.loseVendor(route)
	}
	f.failLeasedAsOldWorker()
}

func (f *handoverFixture) failLeasedAsOldWorker() {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET state='failed',lease_until=NULL,settled_at=now(),paid=true WHERE state='reserved'")
	f.exec("INSERT INTO owner_usage(uid,paid_calls) VALUES ('owner',1) ON CONFLICT(uid) DO UPDATE SET paid_calls=owner_usage.paid_calls+1")
	f.exec("UPDATE sessions SET conversation_id='shown',revision=1,flushed=1,summary_at=now()")
}

// recoverable connects the stores a rescue reads and shows the conversation to its owner.
func (f *handoverFixture) recoverable() {
	f.t.Helper()
	if f.gpu.store.Copies == nil {
		f.gpu.store.Copies = everyCopy{}
	}
	if f.gpu.store.Plans == nil {
		f.gpu.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.System{}}
		f.card("shown", map[string]any{"deleted": false, "discarded": false})
	}
}

func (f *handoverFixture) card(id string, fields map[string]any) {
	f.t.Helper()
	if _, err := f.db.Raw.Doc("users/owner/conversations/"+id).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// rescue runs one tenure of the recovery and returns the totals it logged.
func (f *handoverFixture) rescue(setting chunkRecovery) map[string]any {
	f.t.Helper()
	f.recoverable()
	l := &leader{dsn: f.pool.Config().ConnString(), recovery: true}
	defer l.Close(f.t.Context())
	if !l.Acquire(f.t.Context()) {
		f.t.Fatal("no recovery lock")
	}
	var out bytes.Buffer
	if err := recoverListed(f.t.Context(), slog.New(slog.NewJSONHandler(&out, nil)), f.gpu.store, l, setting, 0); err != nil {
		f.t.Fatal(err)
	}
	if strings.Contains(out.String(), "owner") || strings.Contains(out.String(), "shown") && !strings.Contains(out.String(), "not_shown") {
		f.t.Fatalf("the log names an owner or a conversation: %s", out.String())
	}
	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	var totals map[string]any
	if err := json.Unmarshal([]byte(lines[len(lines)-1]), &totals); err != nil {
		f.t.Fatal(err)
	}
	return totals
}

func (f *handoverFixture) reopen(limit int) {
	f.t.Helper()
	f.rescue(chunkRecovery{count: limit == 0, limit: limit})
}

func wantOutcomes(t *testing.T, totals map[string]any, want map[string]any) {
	t.Helper()
	got, ok := totals["outcomes"].(map[string]any)
	if !ok || !maps.Equal(got, want) {
		t.Fatalf("outcomes %v, want %v", totals["outcomes"], want)
	}
}

// Whatever failed first, a rescued piece has one more vendor send. A second failure, a
// restart or a higher limit never sends it again.
func TestRecoverySendsOnceMore(t *testing.T) {
	t.Parallel()
	for _, pair := range [][2]session.Route{
		{session.Modulate, session.Soniox}, {session.Soniox, session.Modulate}, {session.GPU, session.Modulate},
	} {
		first, second := pair[0], pair[1]
		t.Run(string(first), func(t *testing.T) {
			f := newHandoverFixture(t)
			f.failAsOldWorker(first)
			wantOutcomes(t, f.rescue(chunkRecovery{count: true}), map[string]any{"sendable": 1.0})
			f.want(session.Failed, first)
			wantOutcomes(t, f.rescue(chunkRecovery{limit: 1}), map[string]any{"sent": 1.0})
			f.want(session.Pending, second)
			f.fail(second, refusingVendor{})
			totals := f.rescue(chunkRecovery{limit: 100})
			wantOutcomes(t, totals, map[string]any{})
			if totals["sent_ever"] != 1.0 {
				t.Fatalf("a restart forgot the send: %v", totals)
			}
			f.wantExhausted(second, "unresolved")
		})
	}
}

// The old worker counted a send that may have been billed, but not a refusal.
func TestRecoveredChunkIsMeteredOnce(t *testing.T) {
	t.Parallel()
	for name, counted := range map[string]bool{"already counted": true, "not counted": false} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.failAsOldWorker(session.Modulate)
			if !counted {
				f.exec("UPDATE session_chunks SET paid=false")
				f.exec("UPDATE owner_usage SET paid_calls=0")
			}
			f.reopen(1)
			f.vendor(session.Soniox, &countingVendor{words: heardWords()})
			f.want(session.Complete, session.Soniox)
			f.wantPaidCalls(1)
			var seconds float64
			if err := f.pool.QueryRow(t.Context(), "SELECT speech_seconds FROM owner_usage").Scan(&seconds); err != nil || seconds <= 0 {
				t.Fatalf("speech seconds = %v, %v", seconds, err)
			}
		})
	}
}

// A piece that failed gave its reserved seconds back. A rescue takes them again, or they would be used twice.
func TestRecoveredChunkReservesItsSecondsAgain(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	f.exec(`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"free_period":"2026-12","free_reserved":7,"free_settled":true}'`)
	f.exec(`INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES ('owner','monthly:2026-12','2026-12','processing',5)`)
	f.reopen(1)
	var seconds float64
	var settled bool
	if err := f.pool.QueryRow(t.Context(), `SELECT r.seconds,c.metadata ? 'free_settled' FROM session_audio_reservations r,session_chunks c
 WHERE r.request_key='monthly:2026-12'`).Scan(&seconds, &settled); err != nil || seconds != 12 || settled {
		t.Fatalf("reserved %v, settled %t: %v; want 12 and false", seconds, settled, err)
	}
}

// liveClaim is a live recording with one card that claims this many seconds of it.
func liveClaim(seconds int64) map[string]any {
	start := int64(handoverKeyStart)
	return map[string]any{"recording": true, "claims": []any{map[string]any{
		"conversation_id": "card", "start": time.Unix(start, 0), "end": time.Unix(start+seconds, 0)}}}
}

func TestRecoveryRespectsEveryFence(t *testing.T) {
	t.Parallel()
	for name, fence := range map[string]string{
		"held backfill":              `UPDATE session_chunks SET metadata=metadata||'{"hold_content":"x"}'`,
		"backfill projection":        "UPDATE session_chunks SET backfill_revision=1",
		"saved words":                "UPDATE session_chunks SET result='{}'",
		"saved revision":             "UPDATE session_chunks SET result_revision=1",
		"purge pending":              "UPDATE session_chunks SET staging_purge_at=now()",
		"parked":                     "UPDATE session_chunks SET ready_at='infinity'",
		"expired hold":               "UPDATE session_chunks SET allowance_deadline=now()",
		"journal session":            "UPDATE sessions SET journal_generation=1",
		"deleting owner":             "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),0,'',true,true)",
		"owner purge":                "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')",
		"retained":                   "INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,true FROM sessions",
		"deleted":                    "UPDATE sessions SET deleted_at=now()",
		"queued deletion":            "INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions",
		"privacy changed":            "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),1,'',false,false)",
		"handed back":                "INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)",
		"allowance hold":             "UPDATE queue_tenants SET entitlement_check_at=now()+interval '1 hour'",
		"audio expiring":             "UPDATE session_chunks SET received_at=now()-interval '14 days'",
		"old staged object":          "UPDATE session_chunks SET object_generation=(extract(epoch FROM now()-interval '14 days')*1000000)::bigint",
		"audio removed":              "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL",
		"never shown":                "UPDATE sessions SET conversation_id=NULL",
		"closed as empty":            "UPDATE sessions SET empty_at=now()",
		"closed to new speech":       "UPDATE sessions SET closed_at=now()",
		"summary still due":          "UPDATE sessions SET summary_at=NULL",
		"never sent":                 "UPDATE session_chunks SET authorized_at=NULL",
		"journal":                    `UPDATE session_chunks SET metadata=metadata||'{"journal_content":"x"}'`,
		"recording":                  "UPDATE session_chunks SET kind='native_record'",
		"failed by a current worker": `UPDATE session_chunks SET metadata=metadata||'{"failure_reason":"lease_expired"}'`,
	} {
		for _, route := range []session.Route{session.Modulate, session.GPU} {
			t.Run(name+"/"+string(route), func(t *testing.T) {
				f := newHandoverFixture(t)
				f.failAsOldWorker(route)
				f.exec(fence)
				f.reopen(10)
				f.want(session.Failed, route)
			})
		}
	}
	for name, c := range map[string]struct {
		row     map[string]any
		outcome string
	}{
		"shown":          {row: map[string]any{"deleted": false}, outcome: "sent"},
		"discarded":      {row: map[string]any{"discarded": true}, outcome: "not_shown"},
		"merged away":    {row: map[string]any{"sync_merged_into": "gone"}, outcome: "unknown"},
		"deleted":        {row: map[string]any{"deleted": true}, outcome: "refused"},
		"deleted part":   {row: map[string]any{"deleted_spans": []any{map[string]any{"start": time.Unix(int64(handoverKeyStart), 0), "end": time.Unix(int64(handoverKeyStart)+60, 0)}}}, outcome: "refused"},
		"partly deleted": {row: map[string]any{"deleted_spans": []any{map[string]any{"start": time.Unix(int64(handoverKeyStart)+1, 0), "end": time.Unix(int64(handoverKeyStart)+2, 0)}}}, outcome: "refused"},
		"live recording": {row: map[string]any{"recording": true}, outcome: "recording"},
		"beside a card":  {row: liveClaim(1), outcome: "recording"},
		"inside a card":  {row: liveClaim(3600), outcome: "sent"},
	} {
		t.Run("conversation/"+name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.failAsOldWorker(session.Modulate)
			f.recoverable()
			f.card("shown", c.row)
			start := time.Unix(int64(handoverKeyStart), 0)
			f.card("card", map[string]any{"kind": "conversation", "v3_notes_written": true, "started_at": start, "finished_at": start.Add(time.Hour)})
			checked := c.outcome
			if checked == "sent" {
				checked = "sendable"
			}
			wantOutcomes(t, f.rescue(chunkRecovery{count: true}), map[string]any{checked: 1.0})
			wantOutcomes(t, f.rescue(chunkRecovery{limit: 9}), map[string]any{c.outcome: 1.0})
		})
	}
	t.Run("already sent twice", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.failAsOldWorker(session.Modulate)
		f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"refused"}'`)
		f.reopen(10)
		f.want(session.Failed, session.Modulate)
	})
	t.Run("reported by the GPU", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.gpu.store.SecondTranscriber = false
		f.admit()
		f.failGPU(nil)
		f.gpu.store.SecondTranscriber = true
		f.reopen(10)
		f.want(session.Failed, session.GPU)
	})
	t.Run("refused", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.failAsOldWorker(session.Modulate)
		if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true}); err != nil {
			t.Fatal(err)
		}
		f.reopen(10)
		f.want(session.Failed, session.Modulate)
	})
}

// The recovered words reach the conversation as any late result does, whether it
// was already published from its other audio or discarded as empty.
func TestRecoveredVendorChunkReachesItsConversation(t *testing.T) {
	t.Parallel()
	for name, sibling := range map[string]bool{"published conversation": true, "discarded conversation": false, "never published": false, "edited": true, "deleted": true} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			db := f.db
			ctx := t.Context()
			owner := db.Raw.Collection("users").Doc("owner")
			if _, err := owner.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			now := time.Now()
			codec := crypt.New("0123456789abcdef0123456789abcdef")
			writer := batchconv.SessionWriter{Docs: db.Store, Codec: codec, Clock: clock.Fixed{T: now}, Count: func(string, string, int) {}}
			f.failAsOldWorker(session.Modulate)
			f.exec("UPDATE sessions SET conversation_id=NULL,revision=0,flushed=0,summary_at=NULL")
			sid := f.want(session.Failed, session.Modulate).SessionID
			publish := func() {
				t.Helper()
				// One pass creates the conversation and the next flushes it.
				for range 2 {
					f.tenant(func(a queue.Admitting) error {
						return f.gpu.store.Publish(ctx, a, sid, now.Add(5*time.Minute), writer)
					})
				}
			}
			if sibling {
				f.tenant(func(a queue.Admitting) error {
					key := session.Key("owner", handoverKeyStart+10, sha256.Sum256([]byte("clip")))
					row, _, err := f.gpu.store.Admit(ctx, a, session.Chunk{UID: "owner", Key: key,
						CaptureStart: handoverKeyStart + 10, CaptureEnd: handoverKeyStart + 20, State: session.Pending, Route: session.Soniox,
						Object:   session.ObjectRef{URI: handoverURI("owner", key), Generation: 7},
						Metadata: json.RawMessage(`{"engine_epoch":1,"vendor_spans":[{"start":0,"end":6}]}`)})
					if row.SessionID != sid {
						t.Fatalf("sibling joined %q, want %q", row.SessionID, sid)
					}
					return err
				})
				f.vendor(session.Soniox, &countingVendor{words: heardWords()})
			}
			if name != "never published" {
				publish()
				var closed bool
				if err := f.pool.QueryRow(ctx, "SELECT empty_at IS NOT NULL FROM sessions").Scan(&closed); err != nil || closed == sibling {
					t.Fatalf("session closed as empty = %t, %v", closed, err)
				}
			}
			if sibling {
				f.exec("UPDATE sessions SET summary_at=now()")
			}
			if name == "edited" || name == "deleted" {
				var id string
				if err := f.pool.QueryRow(ctx, "SELECT conversation_id FROM sessions").Scan(&id); err != nil {
					t.Fatal(err)
				}
				ref := owner.Collection("conversations").Doc(id)
				original, readErr := ref.Get(ctx)
				if readErr != nil {
					t.Fatal(readErr)
				}
				fields := original.Data()
				if name == "edited" {
					fields["user_title"] = "mine"
				} else {
					fields["deleted"] = true
				}
				if _, writeErr := ref.Set(ctx, fields); writeErr != nil {
					t.Fatal(writeErr)
				}
				if name == "deleted" {
					f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,conversation_id FROM sessions")
					f.reopen(10)
					f.want(session.Failed, session.Modulate)
					return
				}
			}
			f.reopen(10)
			if !sibling {
				f.want(session.Failed, session.Modulate)
				return
			}
			f.want(session.Pending, session.Soniox)
			late := heardWords()
			late[0].Text = "recovered"
			f.vendor(session.Soniox, &countingVendor{words: late})
			publish()

			if name == "edited" {
				var sessions, blocked int
				if err := f.pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM sessions),
					(SELECT count(*) FROM session_chunks WHERE metadata ? 'phone_retry_blocked')`).Scan(&sessions, &blocked); err != nil || sessions != 1 || blocked != 1 {
					t.Fatalf("sessions %d, blocked chunks %d, %v", sessions, blocked, err)
				}
				return
			}
			// A summary runs once: a conversation that had one gets no second run or push.
			f.exec("UPDATE sessions SET last_chunk_at=now()-interval '1 day'")
			targets, err := f.gpu.store.SummaryTargets(ctx, time.Now(), 10)
			if err != nil || len(targets) != 0 {
				t.Fatalf("summaries due = %v, %v", targets, err)
			}

			var conversation string
			if err = f.pool.QueryRow(ctx, "SELECT conversation_id FROM sessions WHERE revision=flushed AND revision>0 AND session_id=$1", sid).Scan(&conversation); err != nil {
				t.Fatal(err)
			}
			snapshot, err := owner.Collection("conversations").Doc(conversation).Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			raw, err := json.Marshal(map[string]any{"base64": snapshot.Data()["transcript_segments"]})
			if err != nil {
				t.Fatal(err)
			}
			segments, err := codec.Decode("owner", crypt.Transcript{Segments: raw, Compressed: true})
			if err != nil {
				t.Fatal(err)
			}
			encoded, err := json.Marshal(segments)
			if err != nil {
				t.Fatal(err)
			}
			var transcript []struct {
				Text string `json:"text"`
			}
			if err := json.Unmarshal(encoded, &transcript); err != nil {
				t.Fatal(err)
			}
			if !slices.ContainsFunc(transcript, func(line struct {
				Text string `json:"text"`
			}) bool {
				return line.Text == "Recovered" || line.Text == "Recovered word"
			}) {
				t.Fatalf("recovered words missing: %+v", transcript)
			}
		})
	}
}

func TestChunkRecoverySetting(t *testing.T) {
	t.Parallel()
	settings := preflightFullEnv()
	cases := map[string]struct {
		want chunkRecovery
		on   bool
		walk bool
	}{
		"":      {want: chunkRecovery{}, on: false, walk: false},
		"off":   {want: chunkRecovery{}, on: false, walk: false},
		"retry": {want: chunkRecovery{retry: true}, on: true, walk: false},
		"count": {want: chunkRecovery{count: true}, on: true, walk: true},
		"50":    {want: chunkRecovery{limit: 50}, on: true, walk: true},
		"5000":  {want: chunkRecovery{limit: 5000}, on: true, walk: true},
	}
	for raw, tc := range cases {
		settings["GO_BATCH_CHUNK_RECOVERY"] = raw
		var cfg sessionConfig
		if err := cfg.readAll(envLookup(settings)); err != nil || cfg.chunkRecovery != tc.want ||
			cfg.chunkRecovery.on() != tc.on || cfg.chunkRecovery.walk() != tc.walk {
			t.Fatalf("%q: %+v on=%t walk=%t err=%v", raw, cfg.chunkRecovery, cfg.chunkRecovery.on(), cfg.chunkRecovery.walk(), err)
		}
	}
	for _, raw := range []string{"on", "true", "0", "-1", "5001", "50 "} {
		settings["GO_BATCH_CHUNK_RECOVERY"] = raw
		var cfg sessionConfig
		if cfg.readAll(envLookup(settings)) == nil {
			t.Fatalf("accepted %q", raw)
		}
	}
}

type oneCopy session.StagedCopy

func (c oneCopy) Stored(context.Context, queue.Admitting, []session.Chunk) ([]session.StagedCopy, error) {
	return []session.StagedCopy{session.StagedCopy(c)}, nil
}

func TestRecoveryMissingCopy(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	f.gpu.store.Copies = oneCopy(session.CopyHeld) // A lock on a copy is no reason to give its audio up.
	wantOutcomes(t, f.rescue(chunkRecovery{count: true}), map[string]any{"sendable": 1.0})
	f.gpu.store.Copies = oneCopy(session.CopyBarred)
	wantOutcomes(t, f.rescue(chunkRecovery{count: true}), map[string]any{"refused": 1.0})
	f.gpu.store.Copies = oneCopy(session.NoCopy)
	wantOutcomes(t, f.rescue(chunkRecovery{count: true}), map[string]any{"copy_gone": 1.0})
	wantOutcomes(t, f.rescue(chunkRecovery{limit: 1}), map[string]any{"copy_gone": 1.0})
	f.want(session.Failed, session.Modulate)
}

// The limit is how many pieces are ever sent, so a restart can't add a batch. The audio
// that expires first goes first, and only one replica holds the recovery.
func TestRecoveryLimitSurvivesRestarts(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	ctx := t.Context()
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
 metadata,reservation,reserved_at,authorized_at,settled_at)
 SELECT uid,'copy-'||n,session_id,capture_start_s,capture_end_s,state,route,object_uri,(extract(epoch FROM now()-n*interval '1 day')*1000000)::bigint,
 metadata,reservation,reserved_at,authorized_at,settled_at FROM session_chunks CROSS JOIN generate_series(1,6)n`)
	totals := f.rescue(chunkRecovery{count: true})
	wantOutcomes(t, totals, map[string]any{"sendable": 7.0})
	days, ok := totals["copy_expires"].(map[string]any)
	if !ok || len(days) != 7 || totals["people"] != 1.0 || totals["recordings"] != 1.0 || totals["audio_seconds"] == 0.0 {
		t.Fatalf("totals %v", totals)
	}
	sent := func() (keys string) {
		if err := f.pool.QueryRow(ctx, "SELECT COALESCE(string_agg(chunk_key,',' ORDER BY chunk_key),'') FROM session_chunks WHERE state='pending'").Scan(&keys); err != nil {
			t.Fatal(err)
		}
		return keys
	}
	for range 2 {
		f.rescue(chunkRecovery{limit: 2})
		if got := sent(); got != "copy-5,copy-6" {
			t.Fatalf("sent %q", got)
		}
	}
	f.rescue(chunkRecovery{limit: 3})
	if got := sent(); got != "copy-4,copy-5,copy-6" {
		t.Fatalf("sent %q", got)
	}
	dsn := f.pool.Config().ConnString()
	a, b := &leader{dsn: dsn, recovery: true}, &leader{dsn: dsn, recovery: true}
	defer a.Close(ctx)
	defer b.Close(ctx)
	if !a.Acquire(ctx) || b.Acquire(ctx) {
		t.Fatal("expected a single recovery leader")
	}
}

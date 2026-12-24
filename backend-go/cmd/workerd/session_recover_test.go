package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"slices"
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

func (f *handoverFixture) reopen(limit int) {
	f.t.Helper()
	conn, err := f.pool.Acquire(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	defer conn.Release()
	if f.gpu.store.Copies == nil {
		f.gpu.store.Copies = everyCopy{}
	}
	if _, err := f.gpu.store.ReopenInterrupted(f.t.Context(), conn.Conn(), &sessionstore.RecoveryWalk{}, sessionstore.DefaultMaxAttempts, limit); err != nil {
		f.t.Fatal(err)
	}
}

func TestVendorRecoverySendsOnceMore(t *testing.T) {
	for _, order := range [][2]session.Route{{session.Modulate, session.Soniox}, {session.Soniox, session.Modulate}} {
		first, second := order[0], order[1]
		t.Run(string(first), func(t *testing.T) {
			f := newHandoverFixture(t)
			f.failAsOldWorker(first)
			f.reopen(0)
			f.want(session.Failed, first)
			f.reopen(1)
			f.want(session.Pending, second)
			f.fail(second, refusingVendor{})
			f.reopen(1)
			f.wantExhausted(second, "unresolved")
		})
	}
}

func TestGPURecoveryKeepsTheAttemptLimit(t *testing.T) {
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.GPU)
	for range 2 {
		f.reopen(1)
		f.want(session.Pending, session.GPU)
		f.exec("UPDATE session_chunks SET ready_at=now()")
		f.claimGPU(nil)
		f.failLeasedAsOldWorker()
	}
	f.gpu.store.SecondTranscriber = false
	f.reopen(1)
	f.want(session.Failed, session.GPU)
	f.gpu.store.SecondTranscriber = true
	f.reopen(1)
	f.want(session.Pending, session.Modulate)
	f.vendor(session.Modulate, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Modulate)
}

// The old worker counted a send that may have been billed, but not a refusal.
func TestRecoveredChunkIsMeteredOnce(t *testing.T) {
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

func TestRecoveryRespectsEveryFence(t *testing.T) {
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
	settings := preflightFullEnv()
	for raw, want := range map[string]string{"": "off", "off": "off", "count": "count", "on": "on"} {
		settings["GO_BATCH_CHUNK_RECOVERY"] = raw
		var cfg sessionConfig
		if err := cfg.readAll(envLookup(settings)); err != nil || cfg.chunkRecovery != want {
			t.Fatalf("%q: %s %v", raw, cfg.chunkRecovery, err)
		}
	}
	settings["GO_BATCH_CHUNK_RECOVERY"] = "true"
	var cfg sessionConfig
	if cfg.readAll(envLookup(settings)) == nil {
		t.Fatal("accepted an unknown value")
	}
}

type goneCopy struct{}

func (goneCopy) Stored(context.Context, queue.Admitting, []session.Chunk) ([]bool, error) {
	return []bool{false}, nil
}

func TestRecoveryMissingCopy(t *testing.T) {
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	f.gpu.store.Copies = goneCopy{}
	f.reopen(1)
	f.wantExhausted(session.Modulate, "staged_missing")
}

func TestRecoveryReadOnlyAndRestart(t *testing.T) {
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	ctx := t.Context()
	conn, err := f.pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	if _, err = conn.Exec(ctx, "SET default_transaction_read_only=on"); err != nil {
		t.Fatal(err)
	}
	var walk sessionstore.RecoveryWalk
	for i := range 2 {
		done, walkErr := f.gpu.store.ReopenInterrupted(ctx, conn.Conn(), &walk, 3, 0)
		if walkErr != nil || done != (i == 1) {
			t.Fatalf("page %d: done %t, %v", i, done, walkErr)
		}
	}
	if walk.Pieces != 1 || walk.People() != 1 || walk.Recordings() != 1 || walk.Seconds["modulate"] <= 0 || walk.Oldest == "" {
		t.Fatal("incorrect totals")
	}
	f.want(session.Failed, session.Modulate)
	f.exec("UPDATE sessions SET summary_at=NULL")
	var other sessionstore.RecoveryWalk
	if _, err = f.gpu.store.ReopenInterrupted(ctx, conn.Conn(), &other, 3, 0); err != nil || other.Pieces != 0 || other.LeftOut != 1 {
		t.Fatalf("left out: %+v, %v", other, err)
	}
	f.exec("UPDATE sessions SET summary_at=now()")
	f.gpu.store.Copies = everyCopy{}
	type outcome struct {
		pieces int
		err    error
	}
	results := make(chan outcome, 2)
	for range 2 {
		go func() {
			c, e := f.pool.Acquire(ctx)
			if e != nil {
				results <- outcome{0, e}
				return
			}
			defer c.Release()
			var w sessionstore.RecoveryWalk
			_, e = f.gpu.store.ReopenInterrupted(ctx, c.Conn(), &w, 3, 1)
			results <- outcome{w.Pieces, e}
		}()
	}
	a, b := <-results, <-results
	if a.err != nil || b.err != nil || a.pieces+b.pieces != 1 {
		t.Fatalf("replicas: %v %v", a, b)
	}
	f.reopen(1)
	f.want(session.Pending, session.Soniox)
}

func TestRecoveryLeadershipAndBudget(t *testing.T) {
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	f.gpu.store.Copies = everyCopy{}
	ctx := t.Context()
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
 metadata,reservation,reserved_at,authorized_at,settled_at)
 SELECT uid,'copy-'||n,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
 metadata,reservation,reserved_at,authorized_at,settled_at FROM session_chunks CROSS JOIN generate_series(1,200)n`)
	dsn := f.pool.Config().ConnString()
	a, b := &leader{dsn: dsn, recovery: true}, &leader{dsn: dsn, recovery: true}
	defer a.Close(ctx)
	defer b.Close(ctx)
	if !a.Acquire(ctx) || b.Acquire(ctx) {
		t.Fatal("expected a single recovery leader")
	}
	var walk sessionstore.RecoveryWalk
	done, err := f.gpu.store.ReopenInterrupted(ctx, a.conn, &walk, 3, 200)
	if err != nil || done || walk.Pieces != 200 {
		t.Fatalf("first page: %d %t %v", walk.Pieces, done, err)
	}
	a.Close(ctx)
	if !b.Acquire(ctx) {
		t.Fatal("no failover")
	}
	walk = sessionstore.RecoveryWalk{}
	if _, err = b.conn.Exec(ctx, "SET default_transaction_read_only=on"); err != nil {
		t.Fatal(err)
	}
	if _, err = f.gpu.store.ReopenInterrupted(ctx, b.conn, &walk, 3, 0); err != nil || walk.Pieces != 1 {
		t.Fatalf("restart: %d %v", walk.Pieces, err)
	}
}

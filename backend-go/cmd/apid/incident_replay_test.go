package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func missingUpload(t *testing.T, name string) (uploads, uploadFixture, string) {
	t.Helper()
	f := openUpload(t)
	f.put(t, "rollout_cohorts/phone-upload-retry", map[string]any{"schema_version": 1, "environment": "prod", "open": true, "percent": 100, "chunks_per_minute": 8})
	t.Setenv("SYNC_LEDGER_FENCE_MODE", "legacy")
	f.b.mode = ModeRoutes
	f.bind(t)
	for _, item := range recordedUploads(t) {
		if item.Case != name {
			continue
		}
		out := f.post(t, item, "")
		var initial map[string]any
		if out.Code != 202 || json.Unmarshal(out.Body.Bytes(), &initial) != nil {
			t.Fatal("initial upload failed")
		}
		f.counts(t, 1, len(item.Digests))
		if _, err := f.b.audioPool.Exec(t.Context(), `UPDATE session_chunks SET state=CASE WHEN chunk_key=(SELECT min(chunk_key) FROM session_chunks) THEN 'failed' ELSE 'complete' END,
 attempts=1,object_generation=5,route='gpu',settled_at=NULL`); err != nil {
			t.Fatal(err)
		}
		clear(f.objects.staged)
		f.objects.attempts = 0
		handle, ok := initial["job_id"].(string)
		if !ok || handle == "" {
			t.Fatal("missing handle")
		}
		return f, item, handle
	}
	t.Fatal("fixture absent")
	return uploads{}, uploadFixture{}, ""
}

func TestIncidentReplay(t *testing.T) {
	for _, name := range []string{"pcm", "split", "published", "late_share"} {
		t.Run(name, func(t *testing.T) {
			fixture := name
			if name == "published" || name == "late_share" {
				fixture = "split"
			}
			f, item, handle := missingUpload(t, fixture)
			n := len(item.Digests)
			ctx := t.Context()
			q := f.b.audioPool
			revision := int64(1)
			if name == "published" || name == "late_share" {
				var sid string
				if e := q.QueryRow(ctx, "UPDATE sessions SET conversation_id=session_id,revision=1,flushed=1 RETURNING session_id").Scan(&sid); e != nil {
					t.Fatal(e)
				}
				f.put(t, "users/"+uploadOwner+"/conversations/"+sid, map[string]any{"sync_batch_session_id": sid, "sync_batch_session_revision": int64(1), "id": sid, "data_protection_level": "enhanced"})
				revision++
			}
			post := func() any {
				r := f.post(t, item, "")
				var v map[string]any
				if r.Code != 202 || json.Unmarshal(r.Body.Bytes(), &v) != nil || v["job_id"] != handle {
					t.Fatalf("wrong receipt %d %s", r.Code, r.Body)
				}
				f.counts(t, 1, n)
				return v["status"]
			}
			for i := 1; i <= 4; i++ {
				state := post()
				if state != "queued" && state != "processing" || f.objects.attempts != 1 {
					t.Fatalf("attempt %d: %v, writes %d", i, state, f.objects.attempts)
				}
			}
			s := sessionstore.New(q, f.b.jobs)
			leases, err := s.Claim(ctx, session.Modulate, 4, 7200, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatalf("expected one vendor lease: %d %v", len(leases), err)
			}
			l := leases[0]
			k := l.Chunk.Key
			if len(f.objects.staged) != 1 || len(f.objects.staged[k]) == 0 {
				t.Fatal("wrong audio staged")
			}
			w := batchconv.SessionWriter{Docs: f.db.Store, Codec: crypt.New("0123456789abcdef0123456789abcdef"), Clock: clock.Fixed{T: time.Now()}}
			duration := l.Chunk.CaptureEnd - l.Chunk.CaptureStart
			raw := json.RawMessage(fmt.Sprintf(`{"audio_seconds":%g,"speech_seconds":%g,"words":[{"word":"hello","timestamp":[0,%g]}]}`, duration, duration, duration))
			err = f.b.jobs.Tenant(ctx, uploadOwner, func(sc *queue.Scope) error {
				a := sc.Admitting()
				token := l.Reservation()
				ok, e := s.Authorize(ctx, a, k, token)
				if e != nil || !ok {
					return fmt.Errorf("grant: %v %w", ok, e)
				}
				for i := range 2 {
					changed, settleErr := s.Settle(ctx, a, k, token, session.Result{SpeechSeconds: l.Chunk.CaptureEnd - l.Chunk.CaptureStart, Payload: raw, Paid: true})
					if settleErr != nil || changed != (i == 0) {
						return fmt.Errorf("settle %d: %v %w", i, changed, settleErr)
					}
				}
				state, e := s.Status(ctx, a, handle)
				if e != nil || state.Status == "completed" {
					return fmt.Errorf("premature terminal: %s %w", state.Status, e)
				}
				if name == "late_share" {
					f.put(t, "users/"+uploadOwner+"/conversations/"+l.Chunk.SessionID, map[string]any{"sync_batch_session_id": l.Chunk.SessionID, "sync_batch_session_revision": int64(1), "visibility": "public", "id": l.Chunk.SessionID, "data_protection_level": "enhanced"})
				}
				for range 3 {
					if e = s.Publish(ctx, a, l.Chunk.SessionID, time.Now().Add(time.Hour), w); e != nil {
						return e
					}
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			if name == "late_share" {
				var sessions int
				if err = q.QueryRow(ctx, "SELECT count(*) FROM sessions").Scan(&sessions); err != nil || sessions != 1 {
					t.Fatal("created another session")
				}
				if err = f.b.jobs.Tenant(ctx, uploadOwner, func(sc *queue.Scope) error {
					got, readErr := s.Status(ctx, sc.Admitting(), handle)
					if readErr != nil || got.Status != "partial_failure" {
						return fmt.Errorf("late share %v %w", got.Status, readErr)
					}
					return nil
				}); err != nil {
					t.Fatal(err)
				}
				revision = 1
			} else if got := post(); got != "completed" || f.objects.attempts != 1 {
				t.Fatalf("terminal=%v stages=%d", got, f.objects.attempts)
			}
			cards, e := f.db.Raw.Collection("users").Doc(uploadOwner).Collection("conversations").Documents(ctx).GetAll()
			if e != nil || len(cards) != 1 || cards[0].Data()["sync_batch_session_id"] != l.Chunk.SessionID || cards[0].Data()["sync_batch_session_revision"] != revision {
				t.Fatalf("published cards=%d err=%v", len(cards), e)
			}
			var seconds float64
			var calls, untouched int
			if err = q.QueryRow(ctx, `SELECT speech_seconds,paid_calls,(SELECT count(*) FROM session_chunks WHERE state='complete' AND object_generation=5 AND route='gpu') FROM owner_usage WHERE uid=$1`, uploadOwner).Scan(&seconds, &calls, &untouched); err != nil || seconds != l.Chunk.CaptureEnd-l.Chunk.CaptureStart || calls != 1 || untouched != n-1 {
				t.Fatalf("meter %f %d sibling %d: %v", seconds, calls, untouched, err)
			}
		})
	}
}
func TestMissingRetryFences(t *testing.T) {
	for _, name := range []string{"disabled", "mid_stop", "bound_during_write", "live", "prior_device", "new_device", "empty_target", "switch_off", "refunded", "refund_during_write", "wrong_keys", "cancelled", "purge", "deleted", "revocation", "corrupt", "allowance", "privacy", "epoch", "tombstone", "other_generation"} {
		t.Run(name, func(t *testing.T) {
			f, item, _ := missingUpload(t, "pcm")
			exec := func(sql string) {
				if _, err := f.b.audioPool.Exec(t.Context(), sql); err != nil {
					t.Fatal(err)
				}
			}
			deny := func() { f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": false}) }
			switch name {
			case "live":
				exec("UPDATE sessions SET live=true")
			case "new_device":
				exec(`UPDATE session_chunks SET metadata=metadata||'{"client_device_id":"phone"}'::jsonb`)
			case "empty_target":
				exec(`UPDATE session_chunks SET metadata=metadata||'{"client_device_id":"phone","device_target":""}'::jsonb`)
			case "prior_device":
				exec(`UPDATE session_chunks SET metadata=metadata||'{"device_target":"older"}'::jsonb`)
			case "disabled":
				f.put(t, "rollout_cohorts/phone-upload-retry", map[string]any{"open": false})
			case "bound_during_write":
				f.objects.beforeChunk = func() { exec("UPDATE sessions SET conversation_id=session_id") }
			case "mid_stop":
				f.objects.beforeChunk = func() { f.put(t, "rollout_cohorts/phone-upload-retry", map[string]any{"open": false}) }
			case "switch_off":
				t.Setenv("GO_BATCH_GPU_SECOND_TRANSCRIBER", "off")
				f.bind(t)
			case "refunded":
				exec("UPDATE session_chunks SET metadata=metadata || '{\"free_settled\":true}'::jsonb")
			case "refund_during_write":
				f.objects.beforeChunk = func() { exec("UPDATE session_chunks SET metadata=metadata || '{\"free_settled\":true}'::jsonb") }
			case "wrong_keys":
				exec("UPDATE session_external_receipts SET keys=ARRAY[repeat('f',64)]")
			case "cancelled":
				exec("UPDATE session_external_receipts SET cancelled=true")
			case "purge":
				exec("UPDATE session_chunks SET staging_purge_at=now()")
			case "deleted":
				exec("UPDATE sessions SET deleted_at=now()")
			case "revocation":
				f.objects.beforeChunk = deny
			case "corrupt":
				var k string
				if err := f.b.audioPool.QueryRow(t.Context(), "SELECT chunk_key FROM session_chunks").Scan(&k); err != nil {
					t.Fatal(err)
				}
				f.objects.staged[session.IdempotencyKey(k)] = []byte("invalid")
			case "allowance":
				exec("UPDATE session_chunks SET allowance_deadline=now()")
			case "privacy":
				deny()
			case "epoch":
				exec("UPDATE session_chunks SET metadata=metadata || '{\"engine_epoch\":1}'::jsonb")
			case "tombstone":
				exec("UPDATE sessions SET conversation_id='removed'")
				f.put(t, "users/"+uploadOwner+"/deleted_conversations/removed", map[string]any{"deleted": true})
			case "other_generation":
				exec("UPDATE session_chunks SET metadata=metadata || '{\"privacy_generation\":2}'::jsonb")
			}
			r := f.post(t, item, "")
			if name == "bound_during_write" && r.Code != 503 {
				t.Fatalf("binding race status %d", r.Code)
			}
			var v map[string]any
			if r.Code == 202 && (json.Unmarshal(r.Body.Bytes(), &v) != nil || v["status"] != "failed") {
				t.Fatalf("unexpected reply %s", r.Body)
			}
			var n int
			if err := f.b.audioPool.QueryRow(t.Context(), "SELECT count(*) FROM session_chunks WHERE state='failed' AND object_generation=5").Scan(&n); err != nil || n != 1 {
				t.Fatal("changed terminal row")
			}
			if name != "corrupt" && len(f.objects.staged) != 0 {
				t.Fatal("left a newly staged object")
			}
		})
	}
}

// An interrupted retry leaves its copy staged at a generation that no row names.
func TestMissingRetryReusesInterruptedStage(t *testing.T) {
	for _, name := range []string{"reused", "late_refusal", "aging", "aging_held", "corrupt", "old_generation"} {
		t.Run(name, func(t *testing.T) {
			f, item, handle := missingUpload(t, "pcm")
			gate := func(open bool) {
				f.put(t, "rollout_cohorts/phone-upload-retry", map[string]any{"schema_version": 1, "environment": "prod", "open": open, "percent": 100, "chunks_per_minute": 8})
			}
			stop := func() { gate(false) }
			f.objects.beforeChunk, f.objects.failDelete = stop, true
			if r := f.post(t, item, ""); r.Code != 503 || len(f.objects.staged) != 1 {
				t.Fatalf("interrupted retry: %d %s, %d staged", r.Code, r.Body, len(f.objects.staged))
			}
			f.objects.beforeChunk, f.objects.failDelete = nil, false
			gate(true)

			state, generation := "failed", int64(5)
			switch name {
			case "reused":
				state, generation = "pending", 7
			case "aging":
				f.objects.stagedAt = time.Now().Add(-6 * 24 * time.Hour)
			case "aging_held":
				f.objects.stagedAt, f.objects.held = time.Now().Add(-6*24*time.Hour), true
				state, generation = "pending", 7
			case "late_refusal":
				f.objects.beforeChunk = stop
			case "corrupt":
				for k := range f.objects.staged {
					f.objects.staged[k] = []byte("invalid")
				}
			case "old_generation":
				generation = 7
				if _, err := f.b.audioPool.Exec(t.Context(), "UPDATE session_chunks SET object_generation=7"); err != nil {
					t.Fatal(err)
				}
			}
			r := f.post(t, item, "")
			if state == "pending" {
				if got := jobOf(t, r, "queued"); got != handle {
					t.Fatalf("job %s, want %s", got, handle)
				}
			} else if r.Code != 503 {
				t.Fatalf("refused retry: %d %s", r.Code, r.Body)
			}
			var gotState string
			var gotGeneration int64
			if err := f.b.audioPool.QueryRow(t.Context(), "SELECT state,object_generation FROM session_chunks").Scan(&gotState, &gotGeneration); err != nil {
				t.Fatal(err)
			}
			if gotState != state || gotGeneration != generation {
				t.Fatalf("chunk %s at %d, want %s at %d", gotState, gotGeneration, state, generation)
			}
			if f.objects.attempts != 2 || len(f.objects.staged) != 1 {
				t.Fatalf("%d attempts, %d staged, want the earlier copy kept", f.objects.attempts, len(f.objects.staged))
			}
		})
	}
}

func TestMissingRetryLimits(t *testing.T) {
	now := time.Unix(1800000100, 0)
	clock := func() time.Time { return now }
	g := missingRetryGate(clock)
	if g(nil, uploadOwner, 1) {
		t.Fatal("default enrollment")
	}
	control := map[string]any{"schema_version": int64(1), "environment": "prod", "open": true, "percent": int64(0), "qa_owner_sha256": fmt.Sprintf("%x", sha256.Sum256([]byte(uploadOwner))), "chunks_per_minute": int64(2)}
	if g(control, "other", 1) || !g(control, uploadOwner, 2) || g(control, uploadOwner, 1) || !g(control, uploadOwner, 0) {
		t.Fatal("scope or budget")
	}
	now = now.Add(time.Minute)
	if !g(control, uploadOwner, 1) {
		t.Fatal("budget did not refresh")
	}
}

func TestMissingRetryForeignOwner(t *testing.T) {
	f, item, handle := missingUpload(t, "pcm")
	s := sessionstore.New(f.b.audioPool, f.b.jobs)
	var key string
	if err := f.b.audioPool.QueryRow(t.Context(), "SELECT chunk_key FROM session_chunks").Scan(&key); err != nil {
		t.Fatal(err)
	}
	err := f.b.jobs.Tenant(t.Context(), "different-owner", func(sc *queue.Scope) error {
		return s.RetryMissing(t.Context(), sc.Admitting(), item.Content, handle, "", 2, 1, []session.IdempotencyKey{session.IdempotencyKey(key)}, func(queue.Admitting, session.Session) error { return fmt.Errorf("foreign owner passed") }, nil)
	})
	if !errors.Is(err, session.ErrStagedKey) {
		t.Fatalf("foreign owner: %v", err)
	}
}

func TestMissingRetryPriorCard(t *testing.T) {
	for _, tc := range []string{"bound", "missing", "wrong", "ahead", "empty", "quarantine", "silent", "disjoint", "shared", "starred", "closed"} {
		t.Run(tc, func(t *testing.T) {
			f, item, h := missingUpload(t, "split")
			ctx := t.Context()
			var sid string
			if err := f.b.audioPool.QueryRow(ctx, "UPDATE sessions SET revision=1,flushed=1,conversation_id=session_id RETURNING session_id").Scan(&sid); err != nil {
				t.Fatal(err)
			}
			row := map[string]any{"sync_batch_session_id": sid, "sync_batch_session_revision": int64(1)}
			switch tc {
			case "shared":
				row["visibility"] = "public"
			case "starred":
				row["starred"] = true
			case "closed":
				if _, e := f.b.audioPool.Exec(ctx, "UPDATE sessions SET closed_at=now()"); e != nil {
					t.Fatal(e)
				}
			case "silent":
				if _, e := f.b.audioPool.Exec(ctx, "UPDATE session_chunks SET state='silent',session_id=NULL WHERE state='complete'"); e != nil {
					t.Fatal(e)
				}
			case "disjoint":
				if _, e := f.b.audioPool.Exec(ctx, `INSERT INTO sessions SELECT (jsonb_populate_record(NULL::sessions,to_jsonb(s)||'{"session_id":"other","conversation_id":"other"}'::jsonb)).* FROM sessions s LIMIT 1;
				UPDATE session_chunks SET session_id='other' WHERE state='complete'`); e != nil {
					t.Fatal(e)
				}
			case "wrong":
				row["sync_batch_session_id"] = "other"
			case "ahead":
				row["sync_batch_session_revision"] = int64(2)
			case "quarantine":
				row["pre_pairing_quarantined"] = true
			}
			if tc != "missing" {
				f.put(t, "users/"+uploadOwner+"/conversations/"+sid, row)
			}
			r := f.post(t, item, "")
			if tc != "bound" && tc != "empty" {
				if r.Code != 503 || f.objects.attempts != 0 {
					t.Fatalf("accepted invalid binding: %d", r.Code)
				}
				return
			}
			if r.Code != 202 || f.objects.attempts != 1 {
				t.Fatalf("expected one repair: %d %s", r.Code, r.Body)
			}
			if tc == "empty" {
				if _, e := f.b.audioPool.Exec(ctx, "UPDATE session_chunks SET state='complete',result=NULL WHERE state='pending'"); e != nil {
					t.Fatal(e)
				}
				var v map[string]any
				r = f.post(t, item, "")
				if r.Code != 202 || json.Unmarshal(r.Body.Bytes(), &v) != nil || v["status"] != "partial_failure" || v["job_id"] != h {
					t.Fatalf("empty vendor response: %s", r.Body)
				}
			}
		})
	}
}

package main

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestReleasedUploadChecksRecordingAtEachStage(t *testing.T) {
	for _, stage := range []string{"held", "expired", "notice", "queued", "settled", "flush", "immediate", "afterGrace", "beforeGrace"} {
		t.Run(stage, func(t *testing.T) {
			ctx := t.Context()
			f, wire := closedUpload(t, false)
			f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.System{}}
			f.store.Copies = everyCopy{}
			if code := f.post(f.uid, wire); code != 200 {
				t.Fatalf("admit %d", code)
			}
			var key session.IdempotencyKey
			if err := f.pool.QueryRow(ctx, "SELECT session_id,chunk_key FROM session_chunks WHERE allowance_deadline IS NOT NULL").Scan(&f.sid, &key); err != nil {
				t.Fatal(err)
			}
			if stage != "held" {
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
				if _, err := f.pool.Exec(ctx, "UPDATE session_chunks SET allowance_deadline=now()-interval '1 hour'"); err != nil {
					t.Fatal(err)
				}
				if leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute); err != nil || len(leases) > 0 {
					t.Fatalf("expiry %d %v", len(leases), err)
				}
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
			}
			retry := stage == "immediate" || stage == "afterGrace" || stage == "beforeGrace"
			if stage == "immediate" {
				if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET metadata=metadata||'{"client_device_id":"android_0123abcd"}'::jsonb`); err != nil {
					t.Fatal(err)
				}
			}
			original := f.recording()
			remove := func() {
				t.Helper()
				user := f.db.Raw.Collection("users").Doc(f.uid)
				row := original
				if _, err := user.Collection("conversations").Doc("recording").Delete(ctx); err != nil {
					t.Fatal(err)
				}
				marker := user.Collection("deleted_conversations").Doc("recording")
				fields := map[string]any{"created_at": row["created_at"], "started_at": row["started_at"], "deleted_at": time.Now()}
				if stage == "notice" {
					marker = f.db.Raw.Collection("conversation_batch_purge_jobs").Doc("pending")
					fields = map[string]any{"go_owner": f.uid, "conversation_id": "recording", "go_notice_due_at": time.Now()}
				}
				_, err := marker.Set(ctx, fields)
				if err != nil {
					t.Fatal(err)
				}
			}
			before := stage == "held" || stage == "expired" || stage == "notice"
			if before {
				remove()
			}
			claim := session.AllowanceClaim{Seconds: 100, Period: time.Now().UTC().Format("2006-01")}
			got, err := f.store.ReleasePaid(ctx, f.uid, "payment", &claim, false)
			if err != nil || before && (got.Chunks != 0 || got.OverLimit != 1) || !before && got.Chunks != 1 {
				t.Fatalf("release %+v %v", got, err)
			}
			if !before {
				if stage == "queued" {
					leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
					if err != nil || len(leases) != 1 {
						t.Fatalf("lease %d %v", len(leases), err)
					}
					remove()
					f.scope(func(a queue.Admitting) error {
						ok, err := f.store.Authorize(ctx, a, key, leases[0].Reservation())
						if ok || err != nil {
							t.Errorf("grant %v %v", ok, err)
						}
						return nil
					})
				} else {
					f.settle()
					if stage == "afterGrace" {
						f.readSettledUsage()
					}
					if stage == "flush" {
						if err := f.publishExternal(f.runtime.writer); err != nil {
							t.Fatal(err)
						}
					}
					remove()
					f.publishTwice()
				}
			}
			if f.count("SELECT count(*) FROM session_audio_reservations WHERE request_key LIKE 'monthly:%' AND seconds>0") != 0 {
				t.Error("minutes still reserved")
			}
			f.scope(func(a queue.Admitting) error {
				held, err := f.store.HeldAudio(ctx, a)
				if err != nil || held.Count != 1 {
					t.Errorf("held %d %v", held.Count, err)
				}
				return nil
			})
			if docs, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Documents(ctx).GetAll(); err != nil {
				t.Fatal(err)
			} else {
				for _, doc := range docs {
					if len(f.texts(doc.Data())) > 0 {
						t.Fatal("unexpected words")
					}
				}
			}
			if retry {
				user := f.db.Raw.Collection("users").Doc(f.uid)
				if _, err := user.Collection("deleted_conversations").Doc("recording").Delete(ctx); err != nil {
					t.Fatal(err)
				}
				if _, err := user.Collection("conversations").Doc("recording").Set(ctx, original); err != nil {
					t.Fatal(err)
				}
				got, err := f.store.ReleasePaid(ctx, f.uid, "restored", &claim, false)
				if err != nil || got.Chunks != 1 {
					t.Fatalf("retry %+v %v", got, err)
				}
				f.settle()
				f.publishTwice()
				f.readSettledUsage()
				if f.count(`SELECT count(*) FROM session_audio_reservations WHERE request_key LIKE 'monthly:%' AND seconds=3.5`) != 1 {
					t.Error("expected one 3.5 second reservation")
				}
			}
		})
	}
}

func (f *recordFixture) readSettledUsage() {
	f.t.Helper()
	ctx := f.t.Context()
	if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET settled_at=now()-interval '3 hours';
 DELETE FROM session_audio_reservations WHERE request_key='claimat:recordings'`); err != nil {
		f.t.Fatal(err)
	}
	if f.count("SELECT count(*) FROM owner_usage WHERE speech_seconds=3.5 AND paid_calls=1") != 1 {
		f.t.Error("expected one settled result")
	}
	all, _, metered, err := f.store.OwnerSpeech(ctx, f.uid)
	period := time.Now().UTC().Format("2006-01")
	if err != nil || all[period] != 3.5 || metered[period] != 3.5 {
		f.t.Fatalf("speech %.1f metered %.1f, want 3.5 each, err %v", all[period], metered[period], err)
	}
}

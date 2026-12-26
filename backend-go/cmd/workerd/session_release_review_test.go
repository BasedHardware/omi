package main

import (
	"context"
	"testing"
	"time"

	"cloud.google.com/go/firestore"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestReleasedUploadChecksRecordingAtEachStage(t *testing.T) {
	for _, stage := range []string{"held", "expired", "notice", "queued", "settled", "flush"} {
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
			remove := func() {
				t.Helper()
				user := f.db.Raw.Collection("users").Doc(f.uid)
				row := f.recording()
				err := f.db.Raw.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
					if err := tx.Delete(user.Collection("conversations").Doc("recording")); err != nil {
						return err
					}
					if stage == "notice" {
						return tx.Set(f.db.Raw.Collection("conversation_batch_purge_jobs").Doc("pending"), map[string]any{"go_owner": f.uid, "conversation_id": "recording", "go_notice_due_at": time.Now()})
					}
					return tx.Set(user.Collection("deleted_conversations").Doc("recording"), map[string]any{"created_at": row["created_at"], "started_at": row["started_at"], "deleted_at": time.Now()})
				})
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
		})
	}
}

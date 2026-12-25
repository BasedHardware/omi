package main

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The app streamed the first clip live and Python wrote it down. The same audio came again as a
// file and was held. Payment transcribes only the second clip; the phone keeps the first and waits.
func TestAPhoneKeepsAudioThatWasAlreadyRecorded(t *testing.T) {
	for name, expired := range map[string]bool{"held": false, "expired": true} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			db := docstoretest.Open(t)
			at := func(offset float64) time.Time { return time.UnixMicro(int64((handoverKeyStart + offset) * 1e6)) }
			for path, fields := range map[string]map[string]any{
				"users/owner": {},
				"users/owner/conversations/live": {"started_at": at(0), "finished_at": at(10), "source": "omi", "has_content": true,
					"audio_files": []any{map[string]any{"chunk_spans": []any{map[string]any{"start": handoverKeyStart, "end": handoverKeyStart + 10}}}}},
			} {
				if _, err := db.Raw.Doc(path).Set(t.Context(), fields); err != nil {
					t.Fatal(err)
				}
			}
			f.gpu.store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.System{}}
			f.gpu.store.Copies = everyCopy{}
			repeat := f.mustSend(0, clipAt(handoverKeyStart)).Handle
			other := f.mustSend(0, clipAt(handoverKeyStart+7200)).Handle
			if expired {
				f.expireHolds()
			}
			release := func(key string) sessionstore.PaidRelease {
				t.Helper()
				claim := session.AllowanceClaim{Funded: true, Period: time.Now().UTC().Format("2006-01")}
				got, err := f.gpu.store.ReleasePaid(t.Context(), "owner", key, &claim, false)
				if err != nil {
					t.Fatal(err)
				}
				return got
			}
			if got := release("payment"); got.Chunks != 1 || got.Recorded != 1 || got.RecordedSeconds != 10 || f.transcribe() != 1 {
				t.Fatalf("release = %+v", got)
			}
			for range 2 {
				if status, withheld := f.status(repeat); status.Status != "queued" || status.Reason != "allowance_held" || status.Failed != 0 || withheld {
					t.Fatalf("the phone would drop or resend its copy: %+v withheld %t", status, withheld)
				}
				if finished, err := f.gpu.store.Finished(t.Context(), []sessionstore.Upload{{UID: "owner", Handle: repeat}}); err != nil || finished != nil {
					t.Fatalf("a waiting phone is told it finished: %v %v", finished, err)
				}
				// A phone that sends it anyway changes nothing.
				if f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.transcribe() != 0 {
					t.Fatal("repeated audio was transcribed after a resend")
				}
			}
			if status, _ := f.status(other); status.Reason == "allowance_held" || status.Failed != 0 {
				t.Fatalf("the other clip = %+v", status)
			}
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":0}' WHERE metadata ? 'already_recorded'`)
			if got := release("given back"); got.Chunks != 1 || f.transcribe() != 1 {
				t.Fatalf("given back = %+v", got)
			}
		})
	}
}

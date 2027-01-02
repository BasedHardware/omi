package main

import (
	"context"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// newRecordedFixture is an owner whose live recording has the words of the clip at handoverKeyStart.
func newRecordedFixture(t *testing.T) *resendFixture {
	t.Helper()
	f, db := newResendFixture(t), docstoretest.Open(t)
	for path, fields := range map[string]map[string]any{
		"users/owner": {},
		"users/owner/conversations/live": {"started_at": time.UnixMicro(int64(handoverKeyStart * 1e6)), "source": "omi", "client_device_id": "ios_0123abcd", "has_content": true,
			"record_sealed_at": handoverKeyStart + 20, "record_units_landed_seal_at": handoverKeyStart + 20, "record_audio_closed": true,
			"audio_files": []any{map[string]any{"chunk_spans": []any{map[string]any{"start": handoverKeyStart, "end": handoverKeyStart + 10}}}}},
	} {
		if _, err := db.Raw.Doc(path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	f.gpu.store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.System{}}
	f.gpu.store.Copies = everyCopy{}
	return f
}

// pay releases what an owner with unlimited cover has waiting.
func (f *resendFixture) pay(key string) sessionstore.PaidRelease {
	f.t.Helper()
	claim := session.AllowanceClaim{Funded: true, Period: time.Now().UTC().Format("2006-01")}
	got, err := f.gpu.store.ReleasePaid(f.t.Context(), "owner", key, &claim, false)
	if err != nil {
		f.t.Fatal(err)
	}
	return got
}

// The app streamed the first clip live and Python wrote it down. The same audio came again as a
// file and was held. Payment transcribes only the second clip; the phone keeps the first and waits.
func TestAPhoneKeepsAudioThatWasAlreadyRecorded(t *testing.T) {
	t.Parallel()
	for name, expired := range map[string]bool{"held": false, "expired": true} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newRecordedFixture(t)
			repeat := f.mustSend(0, clipAt(handoverKeyStart)).Handle
			other := f.mustSend(0, clipAt(handoverKeyStart+7200)).Handle
			if expired {
				f.expireHolds()
			}
			if got := f.pay("payment"); got.Chunks != 1 || got.Recorded != 1 || got.RecordedSeconds != 10 || f.transcribe() != 1 {
				t.Fatalf("release = %+v", got)
			}
			for range 2 {
				if status, withheld := f.status(repeat); status.Status != "processing" || status.Reason != "batch_unit_held" || status.Failed != 0 || status.PollAfter != 300000 || withheld {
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
			if status, _ := f.status(other); status.Reason != "" || status.Failed != 0 {
				t.Fatalf("the other clip = %+v", status)
			}
			// A failure, before the vendor or after, and a deleted recording are over for the phone all the same.
			const repeated = ` WHERE session_id IN (SELECT session_id FROM session_chunks WHERE metadata ? 'already_recorded')`
			for over, undo := range map[string]string{
				`UPDATE session_chunks SET reservation='r',reserved_at=now(),authorized_at=now()`: `UPDATE session_chunks SET reservation=NULL,reserved_at=NULL,authorized_at=NULL`,
				`UPDATE session_chunks SET allowance_deadline=NULL`:                               `UPDATE session_chunks SET allowance_deadline=settled_at`,
				`UPDATE sessions SET deleted_at=now()`:                                            `UPDATE sessions SET deleted_at=NULL`,
			} {
				f.exec(over + repeated)
				if status, _ := f.status(repeat); status.Failed != 1 || strings.HasSuffix(status.Reason, "_held") {
					t.Fatalf("%s: %+v", over, status)
				}
				if finished, err := f.gpu.store.Finished(t.Context(), []sessionstore.Upload{{UID: "owner", Handle: repeat}}); err != nil || len(finished) != 1 {
					t.Fatalf("%s: finished %v %v", over, finished, err)
				}
				f.exec(undo + repeated)
			}
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":0}' WHERE metadata ? 'already_recorded'`)
			if got := f.pay("given back"); got.Chunks != 1 || f.transcribe() != 1 {
				t.Fatalf("given back = %+v", got)
			}
		})
	}
}

// One upload brought a repeated clip and one that still waits for minutes: a plan does release the
// second, so the phone reads the whole upload as waiting for it.
func TestARepeatedClipNextToAHeldOneStillWaitsForAPlan(t *testing.T) {
	t.Parallel()
	f := newRecordedFixture(t)
	upload := f.mustSend(0, clipAt(handoverKeyStart), clipAt(handoverKeyStart+7200)).Handle
	f.exec(`UPDATE session_chunks SET state='failed',settled_at=now(),metadata=metadata||'{"already_recorded":10}' WHERE capture_start_s=` + strconv.Itoa(handoverKeyStart))
	if status, _ := f.status(upload); status.Status != "queued" || status.Reason != "allowance_held" || status.Failed != 0 {
		t.Fatalf("status = %+v", status)
	}
}

// Next to a clip that is finished no plan has anything left to release, so the upload does not wait for one.
func TestARepeatedClipNextToAFinishedOneIsNotWaiting(t *testing.T) {
	t.Parallel()
	f := newRecordedFixture(t)
	upload := f.mustSend(0, clipAt(handoverKeyStart), clipAt(handoverKeyStart+7200)).Handle
	f.exec(`UPDATE session_chunks SET state='failed',settled_at=now(),metadata=metadata||'{"already_recorded":10}' WHERE capture_start_s=` + strconv.Itoa(handoverKeyStart))
	f.exec(`UPDATE session_chunks SET state='silent',session_id=NULL,settled_at=now() WHERE capture_start_s>` + strconv.Itoa(handoverKeyStart))
	if status, _ := f.status(upload); status.Status != "processing" || status.Reason != "batch_unit_held" || status.Processed != 1 || status.Failed != 0 {
		t.Fatalf("status = %+v", status)
	}
}

// copiesFrom is a bucket that kept only the copies written from a time on.
type copiesFrom int64

func (from copiesFrom) Stored(_ context.Context, _ queue.Admitting, chunks []session.Chunk) ([]session.StagedCopy, error) {
	kept := make([]session.StagedCopy, len(chunks))
	for i, c := range chunks {
		if c.Object.Generation >= int64(from) {
			kept[i] = session.CopyStored
		}
	}
	return kept, nil
}

// One upload brought a repeated clip and one whose stored copy is gone: only the phone can
// send that again, and it does so only once the upload is over.
func TestARepeatedClipDoesNotKeepAPhoneFromResendingItsNeighbour(t *testing.T) {
	t.Parallel()
	f := newRecordedFixture(t)
	repeat, lost := clipAt(handoverKeyStart), clipAt(handoverKeyStart+7200)
	upload := f.mustSend(0, repeat, lost).Handle
	f.expireHolds()
	f.exec(`UPDATE session_chunks SET object_generation=(SELECT min(object_generation) FROM session_chunks)-1000 WHERE capture_start_s>` + strconv.Itoa(handoverKeyStart))
	f.gpu.store.Copies = copiesFrom(f.one("SELECT max(object_generation) FROM session_chunks"))
	if got := f.pay("payment"); got.Recorded != 1 || got.Gone != 1 || got.Chunks != 0 {
		t.Fatalf("release = %+v", got)
	}
	if status, _ := f.status(upload); status.Status != "failed" || status.Failed != 2 || status.PollAfter != 0 {
		t.Fatalf("the phone would wait: %+v", status)
	}
	over := []sessionstore.Upload{{UID: "owner", Handle: upload}}
	if finished, err := f.gpu.store.Finished(t.Context(), over); err != nil || len(finished) != 1 {
		t.Fatalf("finished = %v %v", finished, err)
	}
	again := f.mustSend(600, repeat, lost).Handle
	if n := f.transcribe(); n != 1 {
		t.Fatalf("transcribed %d clips", n)
	}
	if status, _ := f.status(again); status.Failed != 0 || status.Reason == "allowance_expired" || status.Status == "failed" {
		t.Fatalf("after the resend = %+v", status)
	}
}

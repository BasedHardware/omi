package main

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestDiscardedSonioxReplyDoesNotResumeDeletedJob(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	f.discardSonioxReply()
	if !f.vendor(session.Soniox, &countingVendor{words: heardWords()}) {
		t.Fatal("retry did not complete")
	}
	f.want(session.Complete, session.Soniox)
}

func (f *handoverFixture) discardSonioxReply() {
	t := f.t
	ctx := t.Context()
	held, err := f.gpu.claimVendor(ctx, session.Soniox)
	if err != nil || len(held) != 1 {
		t.Fatal("claim", err)
	}
	v := &deletingVendor{send: func() {
		f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"/transcriptions/old"}'`)
		held[0].Until = time.Now()
	}}
	// Treat the reply check as out of time while the SQL grant is still valid.
	f.gpu.store.ReadDeletion = func(ctx context.Context, _ docstore.Live, _ []docstore.DeletionBinding) (bool, error) {
		return false, ctx.Err()
	}
	short, cancel := context.WithCancel(ctx)
	defer cancel()
	send := v.send
	v.send = func() { send(); cancel() }
	if err := f.gpu.executeVendor(ctx, short, ctx, held[0], v); err != nil {
		t.Fatal(err)
	}
	row := f.want(session.Pending, session.Soniox)
	if !v.released || !row.Paid || row.Result != nil || strings.Contains(string(row.Metadata), "vendor_job") {
		t.Fatal("stale Soniox pointer after release")
	}
	f.exec("UPDATE session_chunks SET ready_at=now()")
}

// A temporary refusal allows the ordinary retry above. If the remaining
// claims expire before a grant, a replacement upload must not start over.
func TestReuploadAfterDiscardedPaidReply(t *testing.T) {
	f := newResendFixture(t)
	clip := clipAt(handoverKeyStart)
	f.mustSend(600, clip)
	f.exec(`UPDATE session_chunks SET route='soniox',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'::jsonb`)
	f.discardSonioxReply()
	f.checkPaidReupload(clip)
}

func (f *resendFixture) checkPaidReupload(clip session.Audio) {
	t := f.t
	t.Helper()
	f.loseClaimsBeforeGrant(session.Soniox)
	v := &countingVendor{}
	if f.vendor(session.Soniox, v) {
		t.Fatal("unexpected grant")
	}
	f.want(session.Failed, session.Soniox)
	receipt := f.mustSend(600, clip)
	if f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND route='gpu'") > 0 {
		f.failGPU(new(6.0))
	}
	f.vendor(session.Modulate, v)
	f.vendor(session.Soniox, v)
	if receipt.Inserted || v.sends != 0 {
		t.Fatalf("paid job: reinserted=%t additional sends=%d", receipt.Inserted, v.sends)
	}
	row := f.want(session.Failed, session.Soniox)
	if !row.Paid || row.Result != nil {
		t.Fatal("lost payment evidence or stored the refused reply")
	}
	f.wantPaidCalls(0)
}

// A pause must not outlive the saved Soniox job: a later pass would find it
// swept, and the chunk would fail or be paid for at the other vendor.
func TestRefusedReadKeepsOnlyAResumableSonioxJob(t *testing.T) {
	const job = "/transcriptions/9a1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e"
	for name, test := range map[string]struct {
		grace, age string
		cause      error
		kept       bool
	}{
		"fresh job, brief miss": {"15 minutes", "1 day", context.DeadlineExceeded, true},
		"job about to go":       {"3 minutes", "1 day", context.DeadlineExceeded, false},
		"long wait for a cut":   {"11 minutes", "1 day", docstore.ErrSpanOverlap, false},
		"new audio, long wait":  {"11 minutes", "1 second", docstore.ErrSpanOverlap, true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			clip := clipAt(handoverKeyStart)
			f.mustSend(600, clip)
			f.exec(`UPDATE session_chunks SET route='soniox',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'::jsonb`)
			f.exec(`INSERT INTO soniox_staging(path,retry_at) VALUES ('` + job + `',now()+interval '` + test.grace + `')`)
			f.exec(`UPDATE session_chunks SET received_at=now()-interval '` + test.age + `',metadata=metadata||'{"vendor_job":"` + job + `"}'`)
			read := f.gpu.store.ReadDeletion
			f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
				return false, test.cause
			}
			held, err := f.gpu.claimVendor(t.Context(), session.Soniox)
			if err != nil || len(held) != 1 {
				t.Fatal("claim", err)
			}
			v := &deletingVendor{send: func() { t.Error("sent before a clear read") }}
			if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held[0], v); err != nil {
				t.Fatal(err)
			}
			if kept := strings.Contains(string(f.want(session.Pending, session.Soniox).Metadata), job); kept != test.kept {
				t.Fatalf("job kept = %t", kept)
			}
			if !test.kept {
				// The temporary block has lifted, but the old job cannot resume.
				f.gpu.store.ReadDeletion = read
				f.exec("UPDATE session_chunks SET ready_at=now()")
				f.checkPaidReupload(clip)
			}
		})
	}
}

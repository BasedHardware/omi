package sessionstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSilentUploadStatusIsTerminalAndTenantScoped(t *testing.T) {
	s, q := testStore(t)
	input := []session.Audio{
		{Bytes: []byte("one"), Duration: 2, CaptureStart: 100, Silent: true},
		{Bytes: []byte("two"), Duration: 2, CaptureStart: 105, Silent: true},
	}
	ctx := t.Context()
	intake := session.Intake{Queue: q, Store: s}
	receipt, err := intake.AdmitUpload(ctx, "owner", input, session.UploadDetails{Files: 4, Lane: "backfill"})
	if err != nil {
		t.Fatal(err)
	}
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		status, err := s.Status(ctx, sc.Admitting(), receipt.Handle)
		if err != nil || status.Status != "completed" || status.Files != 4 || status.Total != 2 ||
			status.Processed != 2 || status.Lane != "backfill" || status.Result == nil || status.Result.New == nil {
			t.Fatalf("status: %+v %v", status, err)
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if err := q.Tenant(ctx, "other", func(sc *queue.Scope) error {
		_, err := s.Status(ctx, sc.Admitting(), receipt.Handle)
		if !errors.Is(err, session.ErrAbsent) {
			t.Fatalf("foreign poll: %v", err)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

// Finished agrees with Status on terminal uploads, for several owners in one read.
func TestFinishedMatchesStatusAcrossOwners(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	intake := session.Intake{Queue: q, Store: s}
	silent, err := intake.AdmitUpload(ctx, "owner", []session.Audio{{Bytes: []byte("one"), Duration: 2, CaptureStart: 100, Silent: true}},
		session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		t.Fatal(err)
	}
	var pending session.Chunk
	if err = q.Tenant(ctx, "second", func(sc *queue.Scope) error {
		pending = addComputeChunk(t, s, sc.Admitting(), 200, session.Soniox)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	waited := []Upload{{"owner", silent.Handle}, {"second", pending.Key.UploadID()}, {"other", silent.Handle}, {"owner", "bp_go_absent"}}
	got, err := s.Finished(ctx, waited)
	if err != nil || len(got) != 1 || got[0] != waited[0] {
		t.Fatalf("finished = %v, %v", got, err)
	}
	if _, err = s.pool.Exec(ctx, "UPDATE session_chunks SET state='failed' WHERE chunk_key=$1", pending.Key); err != nil {
		t.Fatal(err)
	}
	if got, err = s.Finished(ctx, waited); err != nil || len(got) != 2 || got[1] != waited[1] {
		t.Fatalf("finished after failure = %v, %v", got, err)
	}
}

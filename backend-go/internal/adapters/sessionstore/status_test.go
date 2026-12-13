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

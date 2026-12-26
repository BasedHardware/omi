package sessionstore

import (
	"errors"
	"testing"
	"time"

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

// An upload whose every chunk lapsed unfunded says so, so the sync edge can take a re-upload as new.
func TestStatusReportsAllowanceExpiry(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	for i, name := range []string{"expired", "mixed", "deleted", "plain"} {
		if err := q.Tenant(ctx, name, func(sc *queue.Scope) error {
			addComputeChunk(t, s, sc.Admitting(), float64(100+i), session.GPU)
			if name == "mixed" {
				addComputeChunk(t, s, sc.Admitting(), 500, session.GPU)
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET upload_ids=ARRAY[$2::text],kind='external_upload',
			allowance_deadline=now()-interval '1 hour' WHERE uid=$1`, name, "bp_go_"+name); err != nil {
			t.Fatal(err)
		}
	}
	// A funded chunk of the same upload ran: its deadline was cleared when it was claimed.
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET allowance_deadline=NULL,state='complete'
		WHERE uid='mixed' AND capture_start_s=500`); err != nil {
		t.Fatal(err)
	}
	// Expire through the real claim path (the GPU route is claimed empty-handed).
	if _, err := s.Claim(ctx, session.GPU, 1, 5, time.Minute); err != nil {
		t.Fatal(err)
	}
	// A failure with no deadline and a deleted session are not expiry.
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET allowance_deadline=NULL WHERE uid='plain'`); err != nil {
		t.Fatal(err)
	}
	if tag, err := s.pool.Exec(ctx, `UPDATE sessions SET deleted_at=now() WHERE uid='deleted'`); err != nil || tag.RowsAffected() != 1 {
		t.Fatalf("delete session: %v %v", tag, err)
	}
	for name, want := range map[string][2]string{
		"expired": {"failed", "allowance_expired"}, "mixed": {"partial_failure", ""},
		"deleted": {"failed", ""}, "plain": {"failed", ""},
	} {
		if err := q.Tenant(ctx, name, func(sc *queue.Scope) error {
			st, err := s.Status(ctx, sc.Admitting(), "bp_go_"+name)
			if err != nil || st.Status != want[0] || st.Reason != want[1] {
				t.Fatalf("%s: %+v %v", name, st, err)
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
	}
}

func TestFinishedWakesForRetryWithoutCommittedRevision(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := addComputeChunk(t, s, a, 100, session.GPU)
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete',result='{}',
			metadata='{"phone_retry":true}' WHERE chunk_key=$1`, c.Key); err != nil {
			return err
		}
		u := Upload{UID: "owner", Handle: c.Key.UploadID()}
		got, err := s.Status(ctx, a, u.Handle)
		if err != nil || got.Status != "failed" {
			t.Fatalf("status = %+v, %v", got, err)
		}
		if finished, err := s.Finished(ctx, []Upload{u}); err != nil || len(finished) != 1 || finished[0] != u {
			t.Fatalf("finished = %v, %v", finished, err)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

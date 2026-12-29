package sessionstore

import (
	"crypto/sha256"
	"errors"
	"slices"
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
			status.Processed != 2 || status.Lane != "backfill" || status.Result == nil || status.Result.New == nil || status.AudioDisposition != "silence_proved" {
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

// A shared chunk can match handles from different GIN groups. Check the
// original owner/handle pairs and every state that can hold back a wake.
func TestFinishedSharedChunks(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'),('b');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,conversation_id,revision,dirty_since,deleted_at)
		VALUES ('a','clean',1,2,'c',0,NULL,NULL),('a','dirty',1,2,'d',1,now(),NULL),
			('a','gone',1,2,'g',0,NULL,now()),('b','clean',1,2,'c',0,NULL,NULL);
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
			state,upload_ids,result,allowance_deadline,metadata) VALUES
			('a','clean','shared',1,2,'complete',ARRAY['first','z-last','mixed','held','other'],NULL,NULL,NULL),
			('a','clean','pending',1,2,'pending',ARRAY['mixed'],NULL,NULL,NULL),
			('a','clean','repeat',1,2,'failed',ARRAY['held','retry'],NULL,now(),'{"already_recorded":1}'),
			('a','clean','failed',1,2,'failed',ARRAY['retry'],NULL,NULL,NULL),
			('a','dirty','empty',1,2,'complete',ARRAY['empty','dirty'],NULL,NULL,NULL),
			('a','dirty','text',1,2,'complete',ARRAY['dirty'],'{}',NULL,NULL),
			('a','gone','deleted',1,2,'pending',ARRAY['gone'],NULL,NULL,NULL),
			('b','clean','own',1,2,'pending',ARRAY['other'],NULL,NULL,NULL)`); err != nil {
		t.Fatal(err)
	}
	waited := []Upload{{"a", "z-last"}, {"a", "first"}, {"b", "first"}, {"a", "mixed"}, {"a", "held"},
		{"a", "retry"}, {"a", "dirty"}, {"a", "empty"}, {"a", "gone"}, {"b", "other"}, {"a", "missing"}, {"a", "z-last"}}
	want := []Upload{{"a", "z-last"}, {"a", "first"}, {"a", "retry"}, {"a", "empty"}, {"a", "gone"}}
	for _, u := range waited {
		if err := q.Tenant(ctx, u.UID, func(sc *queue.Scope) error {
			st, err := s.Status(ctx, sc.Admitting(), u.Handle)
			if err != nil && !errors.Is(err, session.ErrAbsent) {
				return err
			}
			if terminal := err == nil && st.PollAfter == 0; terminal != slices.Contains(want, u) {
				t.Errorf("Status(%v) = %+v, %v", u, st, err)
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
	}
	if got, err := s.Finished(ctx, waited); err != nil || !slices.Equal(got, want) {
		t.Fatalf("finished = %v, %v; want %v", got, err, want)
	}
}

func TestUploadAudioProof(t *testing.T) {
	for _, tc := range []struct {
		saved, text, noSpeech, heard bool
		want                         string
	}{
		{false, false, false, false, "unproved"},
		{false, false, true, true, "unproved"},
		{false, false, true, false, "silence_proved"},
		{true, false, false, false, "stored"},
		{false, true, false, false, ""},
	} {
		var p uploadProof
		p.add(session.Complete, tc.saved, tc.text, tc.noSpeech, tc.heard)
		s := UploadStatus{Status: "completed", Total: 1, Result: &UploadResult{}}
		p.apply(&s)
		if s.AudioDisposition != tc.want || s.Result.AudioDisposition != tc.want {
			t.Fatalf("%+v: %+v", tc, s)
		}
		s.Total++
		p.apply(&s)
		if s.AudioDisposition != "unproved" {
			t.Fatal("unproved sibling released")
		}
	}
}

func TestDeletedUploadHasNoStorageClaim(t *testing.T) {
	var s UploadStatus
	r := &UploadResult{}
	s.addChunk(r, session.Failed, true, false, false, "", false, false)
	s.ownerDeleted = 1
	s.finalize(r, 0, 0, 0)
	(&uploadProof{}).apply(&s)
	if s.Status != "completed" || s.Reason != "conversation_deleted" || s.Failed != 0 || r.Failed != 0 || s.AudioDisposition != "" || r.AudioDisposition != "" {
		t.Fatalf("%+v %+v", s, r)
	}
}

func TestSettledSilenceNeedsWorkerEvidence(t *testing.T) {
	s, q := testStore(t)
	for i, tc := range []struct {
		result session.Result
		want   string
	}{
		{session.Result{SilenceProved: true}, "silence_proved"},
		{session.Result{}, "unproved"},
		{session.Result{SpeechDetectedNoText: true}, "unproved"},
	} {
		start := float64(100 + i*10)
		admitWithMetadata(t, s, "owner", start, 2, "{}", nil)
		settleNext(t, s, "owner", tc.result)
		key := session.Key("owner", start, sha256.Sum256([]byte("clip")))
		if err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
			status, err := s.Status(t.Context(), sc.Admitting(), key.UploadID())
			if err != nil || status.AudioDisposition != tc.want || status.Result == nil || status.Result.AudioDisposition != tc.want {
				t.Fatalf("want %s, got %+v, %v", tc.want, status, err)
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
	}
}

func TestStatusRequiresOwnerDeletionReceipt(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	for _, tc := range []struct{ name, notice, want, reason string }{
		{"missing", "", "failed", ""},
		{"cleanup", "UPDATE session_privacy_purges SET inferred=false WHERE uid=$1", "failed", ""},
		{"merged", "INSERT INTO session_privacy_purges(uid,conversation_id,owner_delete) VALUES ($1,'other',true)", "failed", ""},
		{"storage_off", "INSERT INTO session_privacy_purges(uid) VALUES ($1)", "failed", ""},
		{"owner", "UPDATE session_privacy_purges SET inferred=false,owner_delete=true WHERE uid=$1", "completed", "conversation_deleted"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if err := q.Tenant(ctx, tc.name, func(sc *queue.Scope) error {
				addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
				for _, sql := range []string{"UPDATE session_chunks SET upload_ids=ARRAY['upload'] WHERE uid=$1", "UPDATE sessions SET conversation_id='conv', deleted_at=now() WHERE uid=$1", tc.notice} {
					if sql != "" {
						if _, err := s.pool.Exec(ctx, sql, tc.name); err != nil {
							return err
						}
					}
				}
				got, err := s.Status(ctx, sc.Admitting(), "upload")
				if err != nil || got.Status != tc.want || got.Reason != tc.reason || got.AudioDisposition != "" {
					t.Fatalf("%+v %v", got, err)
				}
				return nil
			}); err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestStatusChunkAudioEvidence(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,conversation_id) VALUES ('owner','s',1,2,'c');
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,upload_ids,result,audio_state,metadata) VALUES
 ('owner','s','text',1,2,'complete',ARRAY['text','mixed'],'{}','row_sync_off',NULL),
 ('owner','s','saved',1,2,'complete',ARRAY['saved','mixed'],'{}','saved',NULL),
 ('owner','s','vendor',1,2,'complete',ARRAY['vendor'],NULL,NULL,'{"vendor_skip":true,"vendor_spans":[{"end":0.2}],"no_speech":true}')`); err != nil {
		t.Fatal(err)
	}
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		for handle, want := range map[string]string{"text": "", "mixed": "", "saved": "stored", "vendor": "unproved"} {
			got, err := s.Status(ctx, sc.Admitting(), handle)
			if err != nil || got.Status != "completed" || got.AudioDisposition != want || got.Result == nil || got.Result.AudioDisposition != want {
				t.Fatalf("%s: %+v %v", handle, got, err)
			}
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

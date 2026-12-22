package main

import (
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A device upload is held for days without cover, then released by a paid save.
// Its words must reach a published conversation from every state a hold leaves.
func TestReleasedDeviceUploadReachesAConversation(t *testing.T) {
	for name, tc := range map[string]struct{ matches, saved, expired bool }{
		"never saved":                           {matches: true},
		"already joined its recording":          {matches: true, saved: true},
		"closed as empty, own conversation":     {saved: true, expired: true},
		"closed as empty, joined a recording":   {matches: true, saved: true, expired: true},
		"expired before it was saved or closed": {matches: true, expired: true},
	} {
		t.Run(name, func(t *testing.T) {
			ctx := t.Context()
			f, wire := closedUpload(t, false)
			now := time.Now()
			f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.Fixed{T: now}}
			recording := f.recording()
			recording["record_audio_closed"] = !tc.matches
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(ctx, recording); err != nil {
				t.Fatal(err)
			}
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit = %d", code)
			}
			if err := f.pool.QueryRow(ctx, `SELECT session_id FROM session_chunks WHERE state='pending' AND allowance_deadline IS NOT NULL`).Scan(&f.sid); err != nil {
				t.Fatalf("the upload was not held: %v", err)
			}
			publish := func() {
				t.Helper()
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
			}
			if tc.saved {
				publish()
				if live := f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL AND live") == 1; live != tc.matches {
					t.Fatalf("joined the recording = %v", live)
				}
			}
			for _, query := range []string{
				`UPDATE session_chunks SET received_at=received_at-interval '5 days',allowance_deadline=allowance_deadline-interval '5 days'`,
				`UPDATE sessions SET last_chunk_at=last_chunk_at-interval '5 days',initialize_started_at=initialize_started_at-interval '5 days'`,
			} {
				if _, err := f.pool.Exec(ctx, query); err != nil {
					t.Fatal(err)
				}
			}
			want := sessionstore.PaidRelease{State: "processing", Chunks: 1, Seconds: 6, Held: 1}
			if tc.expired {
				want.Held, want.Reopened = 0, 1
				if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 hour'`); err != nil {
					t.Fatal(err)
				}
				if leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute); err != nil || len(leases) != 0 {
					t.Fatalf("expired hold was claimed: %+v %v", leases, err)
				}
			}
			if tc.saved && tc.expired {
				publish()
				if f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND conversation_id IS NULL") != 1 {
					t.Fatal("the expired session was not closed as empty")
				}
			}
			claim := session.AllowanceClaim{Funded: true, Period: now.UTC().Format("2006-01")}
			if got, err := f.store.ReleasePaid(ctx, f.uid, "cover-release:test", &claim, false); err != nil || got != want {
				t.Fatalf("release = %+v %v", got, err)
			}
			f.settle()
			publish()
			publish()
			var id string
			if err := f.pool.QueryRow(ctx, `SELECT COALESCE(conversation_id,'') FROM sessions`).Scan(&id); err != nil || id == "" || f.state().flushed != 1 {
				t.Fatalf("released words have no conversation: id=%q flushed=%d %v", id, f.state().flushed, err)
			}
			doc, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Get(ctx)
			if err != nil || doc.Data()["has_content"] != true || doc.Data()["go_batch_cover_released"] != true {
				t.Fatalf("conversation is not published and marked: %v", err)
			}
		})
	}
}

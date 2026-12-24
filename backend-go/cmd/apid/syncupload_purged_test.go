package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	earlyPart = "audio_omimobilebatch_pcm16_16000_1799990000.bin"
	latePart  = "audio_omimobilebatch_pcm16_16000_1800000000.bin"
)

func twoPartUpload(t *testing.T) (f uploads, item uploadFixture, handle string, sessions []string) {
	t.Helper()
	f = openUpload(t)
	item, handle, sessions = f.twoParts(t)
	return f, item, handle, sessions
}

// twoParts admits one upload whose files are hours apart, so each has its own conversation.
func (f *uploads) twoParts(t *testing.T) (item uploadFixture, handle string, sessions []string) {
	t.Helper()
	project := strings.Split(f.db.Raw.Doc("users/owner").Path, "/")[1]
	reader, err := docstore.OpenDeletionReader(t.Context(), docstore.Config{Project: project, Emulator: os.Getenv(docstoretest.HostEnv)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := reader.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	f.b.deletions = reader
	f.put(t, "rollout_cohorts/phone-upload-retry", map[string]any{"schema_version": 1, "environment": "prod", "open": true, "percent": 100, "chunks_per_minute": 8})
	t.Setenv("SYNC_LEDGER_FENCE_MODE", "legacy")
	f.b.mode = ModeRoutes
	f.bind(t)
	raw := slices.Collect(maps.Values(fixture(t, "pcm").Files))[0]
	item = uploadFixture{Files: map[string][]byte{earlyPart: raw, latePart: raw}}
	handle = jobOf(t, f.post(t, item, ""), "queued")
	f.counts(t, 1, 2)
	rows, err := f.b.audioPool.Query(t.Context(), "SELECT session_id FROM sessions ORDER BY capture_start_s")
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	for rows.Next() {
		var sid string
		if err = rows.Scan(&sid); err != nil {
			t.Fatal(err)
		}
		sessions = append(sessions, sid)
	}
	if rows.Err() != nil || len(sessions) != 2 {
		t.Fatalf("sessions %v: %v", sessions, rows.Err())
	}
	f.objects.attempts = 0
	return item, handle, sessions
}

func jobOf(t *testing.T, out *httptest.ResponseRecorder, states ...string) string {
	t.Helper()
	var reply struct {
		Job   string `json:"job_id"`
		State string `json:"status"`
	}
	if out.Code != 202 || json.Unmarshal(out.Body.Bytes(), &reply) != nil || !slices.Contains(states, reply.State) {
		t.Fatalf("reply %d %s, want 202 %v", out.Code, out.Body, states)
	}
	return reply.Job
}

// probe asks for the receipt of an upload without sending it.
func (f *uploads) probe(t *testing.T, item uploadFixture) *httptest.ResponseRecorder {
	t.Helper()
	ask := synchttp.Probe{Conversation: "-"}
	for name, raw := range item.Files {
		ask.Files = append(ask.Files, synchttp.Claim{Name: name, SHA256: fmt.Sprintf("%x", sha256.Sum256(raw))})
	}
	body, err := json.Marshal(ask)
	if err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPut, "/v2/sync-local-files", bytes.NewReader(body))
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("Authorization", apitest.Bearer(uploadOwner))
	r.Header.Set("X-Omi-Wal-Receipt", "lookup")
	out := httptest.NewRecorder()
	f.handler.ServeHTTP(out, r)
	return out
}

func (f *uploads) mark(t *testing.T, conversation string) {
	t.Helper()
	f.put(t, "users/"+uploadOwner+"/deleted_conversations/"+conversation, map[string]any{"deleted": true})
}

// purge runs the real purge of one conversation. The first pass only fences it.
func (f *uploads) purge(t *testing.T, conversation string, passes int) {
	t.Helper()
	f.mark(t, conversation)
	privacy := sessionprivacy.New(f.b.audioPool)
	if err := privacy.EnqueueConversation(t.Context(), uploadOwner, conversation); err != nil {
		t.Fatal(err)
	}
	erase := sessionprivacy.Eraser{
		Remove: func(_ context.Context, _, key string) error {
			delete(f.objects.staged, session.IdempotencyKey(key))
			return nil
		},
		Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
			return false, func(context.Context) error { return nil }, nil
		},
	}
	for range passes {
		if ok, err := privacy.Purge(t.Context(), erase); !ok || err != nil {
			t.Fatal(ok, err)
		}
	}
}

func TestPartlyPurgedUploadKeepsItsReceipt(t *testing.T) {
	for i, name := range []string{"early", "late"} {
		t.Run(name, func(t *testing.T) {
			f, item, handle, sessions := twoPartUpload(t)
			f.purge(t, sessions[i], 2)
			f.counts(t, 1, 1)
			for range 2 {
				for _, out := range []*httptest.ResponseRecorder{f.post(t, item, ""), f.probe(t, item)} {
					if got := jobOf(t, out, "queued"); got != handle {
						t.Fatalf("job %s, want %s", got, handle)
					}
				}
			}
			if f.objects.attempts != 0 {
				t.Fatal("a replay staged audio")
			}
			f.counts(t, 1, 1)

			// Other audio of the purged time has no receipt to answer for it.
			other := uploadFixture{Files: map[string][]byte{[]string{earlyPart, latePart}[i]: {1, 0, 2, 0, 3, 0, 4, 0}}}
			if out := f.post(t, other, ""); out.Code != 409 || f.objects.attempts != 0 {
				t.Fatalf("new audio of a purged time: %d, %d staged", out.Code, f.objects.attempts)
			}

			// The delete mark of the last part ends the receipt before its purge does.
			for _, end := range []func(){func() { f.mark(t, sessions[1-i]) }, func() { f.purge(t, sessions[1-i], 2) }} {
				end()
				for _, out := range []*httptest.ResponseRecorder{f.post(t, item, ""), f.probe(t, item)} {
					if out.Code != 409 || f.objects.attempts != 0 {
						t.Fatalf("wholly deleted: %d %s", out.Code, out.Body)
					}
				}
			}
			f.counts(t, 1, 0)
		})
	}
}

// Audio of a purged time is no reason to move an account to Go.
func TestPurgedTimeDoesNotEnrollAnOwner(t *testing.T) {
	f, item, _, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 2)
	f.purge(t, sessions[1], 2)
	f.python(t)
	f.b.mode = ModeFull
	f.bind(t)
	if out := f.post(t, item, ""); out.Code != 409 || f.objects.attempts != 0 {
		t.Fatalf("purged audio: %d %s", out.Code, out.Body)
	}
	if engine := f.owner(t)["batch_engine"]; engine != "python" {
		t.Fatalf("moved the owner to %v", engine)
	}
}

// A purge that only fenced the parts has not cancelled the receipt yet.
func TestFencedUploadAnswersForWhatIsLeft(t *testing.T) {
	f, item, handle, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 1)
	if got := jobOf(t, f.post(t, item, ""), "queued", "processing"); got != handle {
		t.Fatalf("job %s, want %s", got, handle)
	}
	f.purge(t, sessions[1], 1)
	if out := f.post(t, item, ""); out.Code != 409 || f.objects.attempts != 0 {
		t.Fatalf("wholly deleted: %d %s", out.Code, out.Body)
	}
}

func TestPartlyPurgedUploadWaitsForAnUnreadableMark(t *testing.T) {
	f, item, _, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 2)
	f.b.deletions = nil
	f.bind(t)
	for _, out := range []*httptest.ResponseRecorder{f.post(t, item, ""), f.probe(t, item)} {
		if out.Code != 503 {
			t.Fatalf("unreadable mark: %d %s", out.Code, out.Body)
		}
	}
}

func TestMissingRetryRepairsWhatAPurgeLeft(t *testing.T) {
	f, item, handle, sessions := twoPartUpload(t)
	if _, err := f.b.audioPool.Exec(t.Context(), "UPDATE session_chunks SET state='failed',attempts=1,object_generation=5,route='gpu',settled_at=NULL"); err != nil {
		t.Fatal(err)
	}
	f.purge(t, sessions[0], 2)
	clear(f.objects.staged)
	for range 2 {
		if got := jobOf(t, f.post(t, item, ""), "queued"); got != handle {
			t.Fatalf("job %s, want %s", got, handle)
		}
	}
	var state, sid string
	if err := f.b.audioPool.QueryRow(t.Context(), "SELECT state,session_id FROM session_chunks").Scan(&state, &sid); err != nil {
		t.Fatal(err)
	}
	if state != "pending" || sid != sessions[1] || f.objects.attempts != 1 || len(f.objects.staged) != 1 {
		t.Fatalf("chunk %s of %s, %d attempts, %d staged", state, sid, f.objects.attempts, len(f.objects.staged))
	}
	f.counts(t, 1, 1)
}

// TestUploadGrantsCoverAPartlyPurgedUpload runs the lookup as the login apid has.
func TestUploadGrantsCoverAPartlyPurgedUpload(t *testing.T) {
	f, _ := uploadLogin(t)
	item, handle, sessions := f.twoParts(t)
	f.b.audioPool = f.admin // the handler keeps the login it was bound to
	f.purge(t, sessions[0], 2)
	for _, out := range []*httptest.ResponseRecorder{f.post(t, item, ""), f.probe(t, item)} {
		if got := jobOf(t, out, "queued"); got != handle {
			t.Fatalf("job %s, want %s", got, handle)
		}
	}
}

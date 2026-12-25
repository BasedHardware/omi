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
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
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
	if f.b.deletions == nil {
		f.openMarks(t, "")
	}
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

func (f *uploads) primary(database string) docstore.Config {
	return docstore.Config{Project: strings.Split(f.db.Raw.Doc("users/owner").Path, "/")[1], Database: database, Emulator: os.Getenv(docstoretest.HostEnv)}
}

// openMarks opens the reader of delete marks as startup does.
func (f *uploads) openMarks(t *testing.T, database string) {
	t.Helper()
	f.b.primary = f.primary(database)
	if err := f.b.openDeletions(t.Context()); err != nil {
		t.Fatal(err)
	}
	reader := f.b.deletions
	t.Cleanup(func() {
		if err := reader.Close(); err != nil && status.Code(err) != codes.Canceled {
			t.Error(err)
		}
	})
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

func (f *uploads) unmark(t *testing.T, conversation string) {
	t.Helper()
	if _, err := f.db.Raw.Doc("users/" + uploadOwner + "/deleted_conversations/" + conversation).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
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

// A file can start before a purged time and reach into it. It is refused after
// its bytes were staged, which leaves nothing for a second pass to answer.
func TestNewFileThatReachesAPurgedTime(t *testing.T) {
	f, item, _, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 2)
	passes := 0
	intake, ports, err := f.b.uploadParts(clock.Fixed{T: time.Unix(1800000100, 0)})
	if err != nil {
		t.Fatal(err)
	}
	fence := intake.Fence
	intake.Fence = func(ctx context.Context, uid string, spans []pg.SessionCapture, gap float64, upload func() error) error {
		passes++
		return fence(ctx, uid, spans, gap, upload)
	}
	u, err := synchttp.UploadUnit(ports, intake, userstail.BYOKHeaders())
	if err != nil {
		t.Fatal(err)
	}
	f.serve(t, u)
	clear(f.objects.staged)
	long := bytes.Repeat(item.Files[earlyPart], 1+4*32000/len(item.Files[earlyPart]))
	name := fmt.Sprintf("audio_omimobilebatch_pcm16_16000_%d.bin", 1799990000-int(session.CaptureGap.Seconds())-2)
	out := f.post(t, uploadFixture{Files: map[string][]byte{name: long}}, "")
	if out.Code != 409 || f.objects.attempts == 0 || len(f.objects.staged) != 0 || passes != 1 {
		t.Fatalf("%d %s after %d passes, %d staged, %d left", out.Code, out.Body, passes, f.objects.attempts, len(f.objects.staged))
	}
	f.counts(t, 1, 1)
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

// become puts the account or its upload into a state in which Go may not answer for it.
func (f *uploads) become(t *testing.T, state string) {
	t.Helper()
	owner := fmt.Sprintf("batch_pipeline_prod_owners/%x", sha256.Sum256([]byte(uploadOwner)))
	user := map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "enhanced", "new_free_transcription_grant": true}
	switch state {
	case "python":
		f.python(t)
	case "to_python", "to_go":
		f.put(t, owner, map[string]any{"batch_engine": state, "batch_engine_epoch": 2, "go_batch_external": true})
	case "paused":
		f.open(t, false)
	case "language":
		user["language"] = "ja"
		f.put(t, "users/"+uploadOwner, user)
	case "no plan":
		user["new_free_transcription_grant"] = false
		f.put(t, "users/"+uploadOwner, user)
	case "python receipt":
		var content string
		if err := f.b.audioPool.QueryRow(t.Context(), "SELECT content_id FROM session_external_receipts WHERE committed").Scan(&content); err != nil {
			t.Fatal(err)
		}
		f.put(t, "users/"+uploadOwner+"/sync_content_ledger/"+content, map[string]any{"status": "completed"})
	}
}

// Python has no record of purged times, so it must never get the audio of one,
// whatever has happened to the account since.
func TestPurgedAudioIsNotForwarded(t *testing.T) {
	for _, name := range []string{"unchanged", "python", "to_python", "to_go", "paused", "language", "no plan", "python receipt"} {
		for _, mode := range []SelectionMode{ModeRoutes, ModeFull} {
			t.Run(fmt.Sprintf("%s %v", name, mode), func(t *testing.T) {
				f, item, handle, sessions := twoPartUpload(t)
				f.purge(t, sessions[0], 2)
				forwarded := 0
				f.wave(t, func(*http.Request) (*http.Response, error) {
					forwarded++
					return incumbentReply(202, "{}"), nil
				})
				if mode == ModeFull {
					f.b.mode = ModeFull
					f.bind(t)
				}
				f.become(t, name)
				before := f.owner(t)
				alone := uploadFixture{Files: map[string][]byte{earlyPart: item.Files[earlyPart]}}
				if out := f.post(t, alone, ""); out.Code != 409 {
					t.Errorf("the purged file alone: %d %s", out.Code, out.Body)
				}
				out := f.post(t, item, "")
				if name == "unchanged" || name == "to_go" && mode == ModeFull {
					if got := jobOf(t, out, "queued"); got != handle {
						t.Errorf("job %s, want %s", got, handle)
					}
				} else if out.Code != 409 {
					t.Errorf("one part left: %d %s", out.Code, out.Body)
				}
				f.purge(t, sessions[1], 2)
				if out = f.post(t, item, ""); out.Code != 409 {
					t.Errorf("wholly purged: %d %s", out.Code, out.Body)
				}
				if forwarded != 0 || f.objects.attempts != 0 || !maps.Equal(before, f.owner(t)) {
					t.Errorf("%d uploads forwarded, %d staged, owner %v", forwarded, f.objects.attempts, f.owner(t))
				}
			})
		}
	}
}

// A closed session is fenced half a second short on each side, so its first file starts outside the fence.
func TestStartOfAClosedPurgedSessionIsNotForwarded(t *testing.T) {
	f, item, _, sessions := twoPartUpload(t)
	if _, err := f.b.audioPool.Exec(t.Context(), "UPDATE sessions SET closed_at=clock_timestamp(),capture_end_s=capture_start_s+60"); err != nil {
		t.Fatal(err)
	}
	for _, conversation := range sessions {
		f.purge(t, conversation, 2)
	}
	f.python(t)
	forwarded := 0
	f.wave(t, func(*http.Request) (*http.Response, error) {
		forwarded++
		return incumbentReply(202, "{}"), nil
	})
	for name := range item.Files {
		alone := uploadFixture{Files: map[string][]byte{name: item.Files[name]}}
		if out := f.post(t, alone, ""); out.Code != 409 || forwarded != 0 {
			t.Errorf("%s: %d %s, %d forwarded", name, out.Code, out.Body, forwarded)
		}
	}
}

// A purge that only fenced the parts has not cancelled the receipt yet.
func TestFencedUploadAnswersForWhatIsLeft(t *testing.T) {
	f, item, handle, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 1)
	if got := jobOf(t, f.post(t, item, ""), "queued", "processing"); got != handle {
		t.Fatalf("job %s, want %s", got, handle)
	}
	f.purge(t, sessions[1], 2) // finishes the first and fences the second
	f.counts(t, 1, 1)
	f.unmark(t, sessions[1])
	if out := f.post(t, item, ""); out.Code != 409 || f.objects.attempts != 0 {
		t.Fatalf("wholly deleted: %d %s", out.Code, out.Body)
	}
}

// Production reads a named database, so a mark counts only there.
func TestDeletionMarksComeFromThePrimaryDatabase(t *testing.T) {
	f, item, handle, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 2)
	f.openMarks(t, "omi-uc1")
	f.bind(t)
	f.mark(t, sessions[1])
	if got := jobOf(t, f.post(t, item, ""), "queued"); got != handle {
		t.Fatalf("job %s, want %s", got, handle)
	}
	named := docstoretest.Raw(t, f.b.primary)
	if _, err := named.Doc("users/"+uploadOwner+"/deleted_conversations/"+sessions[1]).Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	if out := f.post(t, item, ""); out.Code != 409 || f.objects.attempts != 0 {
		t.Fatalf("marked in the primary database: %d %s", out.Code, out.Body)
	}
	if err := f.b.closeUploads(); err != nil {
		t.Fatal(err)
	}
	if err := f.b.deletions.Close(); status.Code(err) != codes.Canceled {
		t.Fatalf("shutdown left the reader open: %v", err)
	}
}

// A part that was merged into a card that is gone stays gone.
func TestPartLeftInAMissingCard(t *testing.T) {
	f, item, _, sessions := twoPartUpload(t)
	f.purge(t, sessions[0], 2)
	f.put(t, "users/"+uploadOwner+"/conversations/"+sessions[1], map[string]any{"sync_merged_into": "missing"})
	for _, out := range []*httptest.ResponseRecorder{f.post(t, item, ""), f.probe(t, item)} {
		if out.Code != 409 || f.objects.attempts != 0 {
			t.Fatalf("missing card: %d %s", out.Code, out.Body)
		}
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

	// Any purge may still cover this time until it has read which time it covers.
	if err := sessionprivacy.New(f.b.audioPool).EnqueueConversation(t.Context(), uploadOwner, "another"); err != nil {
		t.Fatal(err)
	}
	if out := f.post(t, item, ""); out.Code != 503 || f.objects.attempts != 0 {
		t.Fatalf("during another purge: %d %s, %d staged", out.Code, out.Body, f.objects.attempts)
	}
	f.purge(t, "another", 2)

	f.objects.beforeChunk = func() {
		var free bool
		if err := f.b.audioPool.QueryRow(t.Context(), "SELECT pg_try_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", uploadOwner).Scan(&free); err != nil || free {
			t.Errorf("a purge could run during the repair: %v", err)
		}
	}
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

// TestUploadGrantsCoverAPartlyPurgedUpload runs the lookup as the login apid has,
// with everything that startup opens for it.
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

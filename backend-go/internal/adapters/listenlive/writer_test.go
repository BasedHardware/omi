package listenlive

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

const userPath = "users/owner"
const convPath = userPath + "/conversations/c"
const sessionPath = userPath + "/recording_sessions/r"

var start = time.Date(2026, 12, 21, 0, 0, 0, 0, time.UTC)

type fixture struct {
	docstoretest.Bench
	*Replay
	now     *clock.Fixed
	enabled bool
}

func (f *fixture) set(t *testing.T, path string, data row) {
	t.Helper()
	if _, err := f.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func (f *fixture) read(t *testing.T, path string) row {
	t.Helper()
	snap, err := f.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func word(text string, start, end float64) soniox.Segment {
	return soniox.Segment{Speaker: "SPEAKER_00", Start: start, End: end, Text: text, Ranges: [][2]float64{{start, end}}}
}

func setup(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{Bench: docstoretest.Open(t), now: &clock.Fixed{T: start}, enabled: true}
	f.set(t, userPath, row{"data_protection_level": "enhanced", "private_cloud_sync_enabled": true})
	f.set(t, convPath, row{"live_producer_version": 1, "id": "c", "data_protection_level": "enhanced", "status": "in_progress", "started_at": start})
	cfg := docstore.Config{Project: strings.Split(f.Raw.Doc(convPath).Path, "/")[1], Emulator: os.Getenv("FIRESTORE_EMULATOR_HOST")}
	zero := 0
	r, err := OpenReplay(t.Context(), cfg, Binding{Owner: "owner", Conversation: "c", Recording: "r", Connection: "conn", Origin: start}, strings.Repeat("z", 32), f.now, soniox.Policy{Mode: "replay_only", Percent: &zero, Language: "en"}, func(time.Time) bool { return f.enabled })
	if err != nil {
		t.Fatal(err)
	}
	f.Replay = r
	t.Cleanup(func() {
		if closeErr := r.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	if err = r.Bind(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err = r.Accept(0, soniox.Frame{Binary: true, Data: make([]byte, 32000)}); err != nil {
		t.Fatal(err)
	}
	if _, err = r.Append(t.Context(), "first", word("Hello", .01, .18)); err != nil {
		t.Fatal(err)
	}
	return f
}

type sink struct{ sends int }

func (s *sink) WriteJSON(any) error { s.sends++; return errors.New("closed") }

func TestLiveTransactionFences(t *testing.T) {
	privacy := fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte("owner")))
	for _, tc := range []struct {
		name, path, key string
		value           any
	}{
		{"producer", sessionPath, "live_producer_token", strings.Repeat("a", 32)},
		{"unknown", convPath, "live_producer_version", 2},
		{"boolean", convPath, "live_producer_version", true},
		{"owner", sessionPath, "uid", "wrong"},
		{"session", sessionPath, "recording_session_id", "other"},
		{"redirect", sessionPath, "conversation_id", "other"},
		{"phase", sessionPath, "lifecycle_phase", "processing"},
		{"token", sessionPath, "listen_producer_token", "batch"},
		{"expired", sessionPath, "lease_expires_at", start},
		{"marker", convPath, "external_data", row{"recording_session_id": "other"}},
		{"projection", convPath, "record_projection_revision", 1},
		{"completed", convPath, "status", "completed"},
		{"deleted", convPath, "deleted", true},
		{"origin", convPath, "started_at", start.Add(time.Second)},
		{"clock", convPath, "audio_timeline", row{"version": 1}},
		{"batch", convPath, "listen_batch_producer", row{"version": 1}},
		{"private", convPath, "data_protection_level", "standard"},
		{"plain", convPath, "transcript_segments", []row{{"text": "plaintext"}}},
		{"part", convPath, "transcript_segments", row{"parts": 1}},
		{"corrupt", convPath, "transcript_segments", "broken"},
		{"receipt", convPath, "live_transcript_replay_receipt", "broken"},
		{"manual", convPath, "manual_speaker_assignments", row{}},
		{"migration", userPath, "migration_status", "moving"},
		{"consent", userPath, "private_cloud_sync_enabled", false},
		{"generation", privacy, "generation", 1},
		{"malformed", privacy, "generation", "0"},
		{"purging", privacy, "purging", true},
		{"blocked", privacy, "blocked", true},
		{"hold", "legal_hold_deletion_gates/owner", "state", "running"},
		{"tombstone", userPath + "/deleted_conversations/c", "deleted", true},
		{"wipe", "account_deletions/owner", "wipe_status", "pending"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := setup(t)
			data := row{}
			if f.Exists(t, tc.path) {
				data = f.read(t, tc.path)
			}
			data[tc.key] = tc.value
			f.set(t, tc.path, data)
			before := f.read(t, convPath)
			if err := f.Renew(t.Context()); err == nil {
				t.Fatal("renewal crossed fence")
			}
			out := &sink{}
			delta, err := f.Deliver(t.Context(), out, "second", word("world", .2, .4))
			if err == nil || len(delta.Segments) > 0 || out.sends != 0 || !sameJSON(before, f.read(t, convPath)) {
				t.Fatal("fenced operation wrote or emitted text")
			}
			if tc.name != "expired" && f.Bind(t.Context()) == nil {
				t.Fatal("unsafe renewal")
			}
		})
	}
}

func TestLiveProofAndRetry(t *testing.T) {
	f := setup(t)
	if err := f.Accept(16001, soniox.Frame{Binary: true, Data: []byte{0, 0}}); err == nil {
		t.Fatal("accepted discontinuity")
	}
	for _, bad := range []soniox.Segment{word("late", 1, 1.2), word("overlap", .1, .3), word("invalid", .2, .2), word("off-grid", .20001, .3)} {
		if _, err := f.Append(t.Context(), "bad", bad); !errors.Is(err, ErrFenced) {
			t.Fatal("unproven word")
		}
	}
	out := &sink{}
	delta, err := f.Deliver(t.Context(), out, "second", word("world", .2, .4))
	if err == nil || out.sends != 1 || !slices.Equal(delta.Removed, []string{"second"}) {
		t.Fatal("missing committed write before disconnect")
	}
	before := f.read(t, convPath)
	if _, err = f.Deliver(t.Context(), out, "second", word("world", .2, .4)); err != nil || out.sends != 1 || !sameJSON(before, f.read(t, convPath)) {
		t.Fatal("committed word replayed")
	}
	f.tail = proof{} // No receiver proof survives restart.
	if _, err = f.Append(t.Context(), "third", word("today", .5, .6)); err != nil {
		t.Fatal(err)
	}
	tr, err := f.decode(f.read(t, convPath))
	if err != nil || len(tr.lines) != 1 || tr.lines[0].Text != "Hello world today" || tr.lines[0].CaptureStart != nil || tr.lines[0].CaptureEnd != nil {
		t.Fatal("reconstituted receiver proof from timestamps")
	}
}

func TestLivePolicyAndLease(t *testing.T) {
	f := setup(t)
	original := f.read(t, sessionPath)
	if until, ok := original["lease_expires_at"].(time.Time); !ok || !until.Equal(start.Add(300*time.Second)) {
		t.Fatal("lease duration")
	}
	f.now.T = start.Add(300 * time.Second)
	if _, err := f.Append(t.Context(), "expired", word("late", .2, .4)); err == nil {
		t.Fatal("expired lease")
	}
	f.enabled = false
	if f.Bind(t.Context()) == nil {
		t.Fatal("renewed disabled policy")
	}
	f.enabled = true
	if err := f.Bind(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.enabled = false
	if _, err := f.Append(t.Context(), "disabled", word("late", .2, .4)); err == nil {
		t.Fatal("wrote after revocation")
	}
	*f.policy.Percent = 1
	f.enabled = true
	if f.Bind(t.Context()) == nil {
		t.Fatal("positive policy")
	}
}

func TestLiveEmulatorOnly(t *testing.T) {
	zero := 0
	for _, cfg := range []docstore.Config{{Project: "demo-a"}, {Project: "prod", Emulator: "127.0.0.1:1"}, {Project: "demo-a", Emulator: "remote.invalid:443"}} {
		if _, err := OpenReplay(t.Context(), cfg, Binding{Owner: "o", Conversation: "c", Recording: "r", Connection: "connection", Origin: start}, strings.Repeat("a", 32), clock.Fixed{T: start}, soniox.Policy{Mode: "replay_only", Percent: &zero, Language: "en"}, func(time.Time) bool { return true }); err == nil {
			t.Fatal("non-emulator store admitted")
		}
	}
}

func TestLiveAmbiguousCommitCannotProveBehindTail(t *testing.T) {
	f := setup(t)
	old := f.tail
	second := word("Hi!", .2, .4)
	second.Speaker = "SPEAKER_01"
	if _, err := f.Append(t.Context(), "second", second); err != nil {
		t.Fatal(err)
	}
	// Firestore accepted the second speaker but its acknowledgement was
	// lost. The receiver still has the first speaker's proof on retry.
	f.tail = old
	retry, err := f.Append(t.Context(), "second", second)
	if err != nil || len(retry.Segments) != 0 {
		t.Fatal("duplicate delivered")
	}
	if _, err = f.Append(t.Context(), "third", word("again", .5, .6)); err != nil {
		t.Fatal(err)
	}
	tr, err := f.decode(f.read(t, convPath))
	if err != nil || len(tr.lines) != 2 || tr.lines[0].Text != "Hello again" ||
		tr.lines[0].CaptureStart != nil || tr.lines[0].CaptureEnd != nil {
		t.Fatal("stale proof bridged another speaker")
	}
}

func TestLiveLegacyDoesNotEnroll(t *testing.T) {
	f := setup(t)
	conversation := f.read(t, convPath)
	delete(conversation, "live_producer_version")
	f.set(t, convPath, conversation)
	before := f.read(t, sessionPath)
	if !errors.Is(f.Bind(t.Context()), ErrFenced) {
		t.Fatal("reclaimed an unmarked row")
	}
	if _, err := f.Append(t.Context(), "word", word("legacy", .2, .4)); !errors.Is(err, ErrFenced) {
		t.Fatal("appended to an unmarked row")
	}
	if !sameJSON(before, f.read(t, sessionPath)) || !sameJSON(conversation, f.read(t, convPath)) {
		t.Fatal("mutated legacy binding")
	}
}

func TestLiveClaimFailureBoundary(t *testing.T) {
	f := setup(t)
	before := f.read(t, sessionPath)
	// Store checks the pin both before entering and after staging writes.
	checks := 0
	f.current = func(time.Time) bool { checks++; return checks == 1 }
	if attempted, err := f.Claim(t.Context()); err == nil || !attempted {
		t.Fatal("possible write permitted proxy")
	}
	if attempted, err := f.Claim(t.Context()); err == nil || attempted {
		t.Fatal("unavailable policy reached write")
	}
	if !sameJSON(before, f.read(t, sessionPath)) {
		t.Fatal("rotated policy wrote lease")
	}
}

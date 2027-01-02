package playbackworker

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

type fake struct {
	snapshot
	locked, admission, guard, stampErr, sourceErr, validateErr, queueErr, errorMarker error
	published, released, encoded, stamped                                             int
	key, marker, name                                                                 string
	scheduled                                                                         time.Time
	replacement                                                                       []byte
	spans                                                                             []pb.Span
	update                                                                            doc
}

func (f *fake) acquire(context.Context, job) (string, error) { return "token", f.locked }
func (f *fake) release(context.Context, job, string) error   { f.released++; return nil }
func (f *fake) load(context.Context, apix.Call, job) (snapshot, error) {
	return f.snapshot, f.admission
}
func (f *fake) check(_ context.Context, _ apix.Call, _ *build, d doc) error {
	if f.guard != nil {
		return f.guard
	}
	if d != nil {
		f.stamped++
		f.update = d
		return f.stampErr
	}
	return nil
}
func (f *fake) cached(_ context.Context, b *build) ([]pb.Span, bool, error) {
	return f.spans, f.key == b.key(), nil
}
func (f *fake) publish(_ context.Context, c apix.Call, b *build, _ []byte, spans []pb.Span, guard func(apix.Call) error) error {
	if err := guard(c); err != nil {
		return err
	}
	f.key = b.key()
	f.published++
	f.spans = spans
	return nil
}
func (f *fake) mark(_ context.Context, c apix.Call, _ *build, s string, guard func(apix.Call) error) error {
	if err := guard(c); err != nil {
		return err
	}
	f.marker = s
	return f.errorMarker
}
func (f *fake) PCM(context.Context, string, pb.Part) ([]byte, error) {
	return make([]byte, 64000), f.sourceErr
}
func (f *fake) Validate(context.Context, string, []pb.Part) error { return f.validateErr }
func (f *fake) Encode(_ context.Context, pcm []byte) ([]byte, error) {
	f.encoded++
	if len(pcm) == 0 {
		return nil, pb.ErrInvalid
	}
	return []byte("mp3"), nil
}
func (f *fake) Dispatch(_ context.Context, _ apix.Call, id string, payload []byte, at time.Time) (bool, error) {
	f.name, f.replacement, f.scheduled = id, payload, at
	return false, f.queueErr
}
func (f *fake) worker() *Worker {
	return &Worker{bucket: func(context.Context, string) (string, error) { return "test", nil }, auth: f, blobs: f, queue: f, encoder: f, sources: f, clock: clock.Fixed{T: time.Unix(0, 0)}, attempts: 5}
}
func task(t *testing.T, data string, retry int) api.Task {
	t.Helper()
	var payload map[string]json.RawMessage
	if err := json.Unmarshal([]byte(data), &payload); err != nil {
		t.Fatal(err)
	}
	return api.Task{UID: "u", Conversation: "c", FileID: "f", Retry: retry, Payload: payload}
}
func run(t *testing.T, w *Worker, input api.Task, code int, state string) {
	t.Helper()
	got, out := w.Merge(t.Context(), apitest.CallForTest(t, ""), input)
	if got != code || out.State != state {
		t.Fatalf("got %d %+v want %d %s", got, out, code, state)
	}
}

const v2 = `{"schema_version":2,"uid":"u","conversation_id":"c","on_demand":true,"requested_at":3600}`
const v1 = `{"schema_version":1,"uid":"u","conversation_id":"c","audio_file_id":"f","timestamps":[101.0]}`

func TestStampRecovery(t *testing.T) {
	s, d := fixture(t)
	f := &fake{snapshot: s, stampErr: errRetry}
	run(t, f.worker(), task(t, v2, 0), 503, "retry")
	f.stampErr = nil
	run(t, f.worker(), task(t, v2, 1), 200, "done")
	if f.encoded != 1 || f.published != 1 || f.released != 2 || f.stamped != 2 || f.key != "playback/u/c/conversation-"+pb.Text(d["fingerprint"])+".mp3" {
		t.Fatal(f)
	}
	info, ok := f.update["conversation_audio"].(doc)
	if !ok || info["duration"] != 4.75 || info["captured_duration"] != 1.0 {
		t.Fatal(info)
	}
	maps.Copy(f.owner, f.update)
	run(t, f.worker(), task(t, v2, 2), 200, "exists")
}

func TestFileAndFailures(t *testing.T) {
	s, _ := fixture(t)
	file := snapshot{owner: doc{"audio_files": s.recordings["r"]["audio_files"]}}
	f := &fake{snapshot: file}
	run(t, f.worker(), task(t, v1, 0), 200, "done")
	run(t, f.worker(), task(t, v1, 1), 200, "exists")
	if f.encoded != 1 || f.key != "playback/u/c/f.mp3" || f.stamped != 0 {
		t.Fatal(f)
	}
	run(t, (&fake{snapshot: s}).worker(), task(t, v1, 0), 200, "superseded")
	for _, tc := range []struct {
		f             *fake
		code          int
		state, marker string
	}{
		{&fake{locked: errLocked}, 409, "locked", ""},
		{&fake{admission: docstore.ErrOwnerDeleting}, 409, "account_pending_deletion", ""},
		{&fake{admission: errCutover}, 200, "skipped", ""},
		{&fake{guard: pb.ErrDeleted}, 200, "dropped", ""},
		{&fake{sourceErr: pb.ErrMissing}, 200, "dropped", "chunks_missing"},
		{&fake{validateErr: ErrChanged}, 200, "unavailable", "source_changed"},
		{&fake{sourceErr: pb.ErrInvalid}, 200, "failed_final", "merge_failed"},
		{&fake{sourceErr: pb.ErrMissing, errorMarker: errRetry}, 503, "retry", "chunks_missing"},
		{&fake{guard: ErrDestructive}, 200, "deferred", ""},
	} {
		tc.f.snapshot = file
		run(t, tc.f.worker(), task(t, v1, 4), tc.code, tc.state)
		if tc.f.marker != tc.marker || tc.f.published != 0 {
			t.Fatal(tc.f)
		}
	}
	f = &fake{snapshot: file, sourceErr: pb.ErrInvalid}
	run(t, f.worker(), task(t, v1, 0), 500, "retry")
	if f.marker != "" {
		t.Fatal(f)
	}
	w := f.worker()
	w.onDemand = true
	run(t, w, task(t, v1, 0), 200, "deferred_until_playback")
	if f.update["playback_eager_epoch"] != "token" {
		t.Fatal(f)
	}
}

func TestReadiness(t *testing.T) {
	s, d := fixture(t)
	f := &fake{snapshot: s, sourceErr: pb.ErrPending}
	run(t, f.worker(), task(t, v2, 0), 200, "deferred")
	if f.name != "amc-c-"+pb.Text(d["fingerprint"])+"-d1-pr1" || f.scheduled.Unix() != 60 {
		t.Fatal(f.name, f.scheduled)
	}
	f.queueErr = errRetry
	run(t, f.worker(), task(t, string(f.replacement), 0), 503, "retry")
	f.queueErr = nil
	f.sourceErr = nil
	f.guard = ErrDestructive
	run(t, f.worker(), task(t, string(f.replacement), 0), 200, "deferred")
	if f.name != "amc-c-"+pb.Text(d["fingerprint"])+"-d1-dd1-pr2" {
		t.Fatal(f.name)
	}
	f.guard = nil
	f.sourceErr = pb.ErrPending
	run(t, f.worker(), task(t, `{"schema_version":2,"piece_readiness_deferrals":6}`, 0), 200, "unavailable")
	if f.marker != "piece_readiness_expired" {
		t.Fatal(f)
	}
	f.locked = errLocked
	run(t, f.worker(), task(t, `{"schema_version":2,"fingerprint":"stale"}`, 0), 200, "superseded")
	f.locked = nil
	run(t, f.worker(), task(t, `{"schema_version":2,"piece_readiness_scope":"stale"}`, 0), 200, "superseded")
}

func TestEncoder(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); errors.Is(err, exec.ErrNotFound) {
		t.Skip("optional real encoder smoke")
	}
	e, err := NewEncoder(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	data, err := e.Encode(t.Context(), make([]byte, 32000))
	if err != nil || len(data) < 6000 || len(data) > 7000 || !bytes.Contains(data, []byte{0xff, 0xf3}) {
		t.Fatal(err, len(data))
	}

	path := filepath.Join(t.TempDir(), "synthetic.mp3")
	if err = os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
	decoded, err := exec.CommandContext(t.Context(), "ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "pipe:1").Output()
	if err != nil || len(decoded) != 32000 {
		t.Fatalf("decoded %d bytes, want 32000: %v", len(decoded), err)
	}
}

type partialSources struct{ *fake }

func (partialSources) PCM(_ context.Context, _ string, p pb.Part) ([]byte, error) {
	if p.File["id"] == "lost" {
		return nil, pb.ErrMissing
	}
	return make([]byte, 64000), nil
}

func TestMissingPartNeverStampsAShortFile(t *testing.T) {
	// Eager and unstamped: the only build that used to skip a missing part.
	const eager = `{"schema_version":2,"uid":"u","conversation_id":"c"}`
	owner := func(second string) doc {
		return doc{"id": "c", "started_at": time.Unix(100, 0).UTC(), "audio_files": []any{
			doc{"id": "kept", "chunk_timestamps": []any{101.0}}, doc{"id": second, "chunk_timestamps": []any{301.0}}}}
	}
	for _, payload := range []string{eager, v2} {
		f := &fake{owner: owner("lost")}
		w := f.worker()
		w.sources = partialSources{f}
		run(t, w, task(t, payload, 0), 200, "dropped")
		if f.encoded != 0 || f.published != 0 || f.stamped != 0 || f.marker != "chunks_missing" {
			t.Fatalf("encoded %d, published %d, stamped %d, marker %q", f.encoded, f.published, f.stamped, f.marker)
		}
	}
	f := &fake{owner: owner("also")}
	w := f.worker()
	w.sources = partialSources{f}
	run(t, w, task(t, eager, 0), 200, "done")
	if f.stamped != 1 || len(f.spans) != 2 {
		t.Fatalf("complete build: stamped %d, spans %v", f.stamped, f.spans)
	}
}

func TestCachedShortManifestIsRenderedAgain(t *testing.T) {
	const eager = `{"schema_version":2,"uid":"u","conversation_id":"c"}`
	for _, lost := range []bool{false, true} {
		second := "also"
		if lost {
			second = "lost"
		}
		f := &fake{owner: doc{"id": "c", "started_at": time.Unix(100, 0).UTC(), "audio_files": []any{
			doc{"id": "kept", "chunk_timestamps": []any{101.0}}, doc{"id": second, "chunk_timestamps": []any{301.0}}}}}
		j, err := parse(task(t, eager, 0))
		if err != nil {
			t.Fatal(err)
		}
		b := &build{job: j, snapshot: f.snapshot}
		if err = b.prepare(false); err != nil {
			t.Fatal(err)
		}
		f.key, f.spans = b.key(), []pb.Span{{File: "kept", Wall: 1, Length: 2}}
		w := f.worker()
		w.sources = partialSources{f}
		if lost {
			run(t, w, task(t, eager, 0), 200, "dropped")
			if f.stamped != 0 || f.published != 0 {
				t.Fatal("stamped a cached file without every part")
			}
			continue
		}
		run(t, w, task(t, eager, 0), 200, "done")
		if f.encoded != 1 || f.published != 1 || f.stamped != 1 || len(f.spans) != 2 {
			t.Fatalf("encoded %d, published %d, stamped %d, spans %v", f.encoded, f.published, f.stamped, f.spans)
		}
	}
}

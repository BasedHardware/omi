package listenbatch

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

var now = time.Date(2026, 12, 20, 12, 0, 0, 0, time.UTC)

type fixture struct {
	docstoretest.Bench
	*Producer
	user, conv, session, job, privacy string
}

func seed(t *testing.T) fixture {
	t.Helper()
	return seedWithPrivacy(t, true)
}

func seedWithPrivacy(t *testing.T, initialized bool) fixture {
	t.Helper()
	bench := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "owner")
	b := Binding{Owner: uid, Conversation: "c", Recording: "r", Device: "device", Origin: "origin", Generation: 3, Grace: time.Minute, Timeout: 2 * time.Minute,
		Policy: rules.BatchPolicy{Platform: "ios", Source: "omi", Language: "en", Primary: "en", Expected: []string{"en"}, PrivateSync: true, Outbox: true, Pusher: true, Reconnect: true, QuietCheck: true}}
	p, err := New(b, bench.Store, redis, clock.Fixed{T: now}, func() { t.Error("missed epoch") })
	if err != nil {
		t.Fatal(err)
	}
	user := "users/" + uid
	f := fixture{Bench: bench, Producer: p, user: user, conv: user + "/conversations/c", session: user + "/recording_sessions/r",
		job: "conversation_finalization_jobs/" + finalization.QuietID(finalization.Ref{Owner: uid, ID: "c"}), privacy: fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(uid)))}
	f.set(t, user, row{"private_cloud_sync_enabled": true, "time_zone": "UTC"})
	if initialized {
		f.set(t, f.privacy, row{"generation": 3})
	}
	start, end := now.Add(-30*time.Second), now.Add(-time.Second)
	f.set(t, f.conv, row{"id": "c", "created_at": start, "started_at": start, "recorded_start": start, "recorded_end": start, "finished_at": end, "source": "omi", "language": "en", "client_device_id": "device", "client_platform": "ios",
		"status": "in_progress", "private_cloud_sync_enabled": true, "external_data": row{"server_batch_only": true, "recording_session_id": "r", "recording_origin_id": "origin"},
		"record_lane_owner": "batch_live_v1", "has_content": true, "server_batch_audio_start": float64(start.Unix()), "server_batch_audio_end": float64(end.Unix()),
		field: row{"version": 1, "origin_id": "origin", "phase": "disconnected", "drained": true, "token": "old", "recording_session_id": "r",
			"deadline_at": now.Add(time.Minute), "boundary_at": start.Add(4 * time.Hour)}})
	f.set(t, f.session, row{"uid": uid, "conversation_id": "c", "recording_session_id": "r", "lifecycle_phase": "in_progress", "listen_producer_token": "old"})
	f.set(t, f.job, row{"uid": uid, "conversation_id": "c", "kind": "listen_quiet_check", "status": "waiting_quiet", "dispatch_generation": 1, "due_at": now.Add(2 * time.Minute), "reconcile_after_at": now.Add(2 * time.Minute)})
	return f
}

func (f fixture) set(t *testing.T, path string, data row) {
	t.Helper()
	if _, err := f.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func (f fixture) read(t *testing.T, path string) row {
	t.Helper()
	s, err := f.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return s.Data()
}

func (f fixture) epoch(t *testing.T, suffix string) {
	t.Helper()
	val, ok, err := f.redis.Get(t.Context(), "listen:conv_epoch:"+f.binding.Owner+":c")
	if err != nil || !ok || !strings.HasSuffix(val, ":"+suffix) {
		t.Fatalf("epoch %q, %v", val, err)
	}
}

type frozen struct{ clock.Fixed }

func (frozen) After(time.Duration) <-chan time.Time { return nil }

type peer struct {
	side   rules.Side
	token  string
	onSeal func()
}

func (*peer) Receive(listen.Session) (listen.Message, *rules.Peer) {
	return listen.Message{}, &rules.Peer{Ending: rules.EndedWithCode, Code: 1000}
}
func (*peer) Send(listen.Session, listen.Message) error { return nil }
func (p *peer) End(_ listen.Session, s rules.Side)      { p.side = s }
func (*peer) Abort(listen.Session)                      {}
func (*peer) Delivered(listen.Session)                  {}
func (*peer) Accept(context.Context, listen.Session, listen.BatchFrame) error {
	return errors.New("unexpected audio")
}
func (*peer) Control(context.Context, listen.Session, []byte) error {
	return errors.New("unexpected control")
}
func (p *peer) Seal(context.Context, listen.Session) (listen.BatchSeal, error) {
	if p.onSeal != nil {
		p.onSeal()
	}
	return listen.BatchSeal{ProducerToken: p.token}, nil
}
func (*peer) Decode([]byte, []byte) ([]byte, error) { return nil, errors.New("unexpected decode") }

func (f fixture) run(t *testing.T) uint16 {
	t.Helper()
	s := &peer{token: f.token}
	batch := listen.Batch{Producer: f.Producer, Sink: s, Audio: listen.EdgeAudio{Decoder: s, Rate: 16000}, Opening: []byte("{}")}
	batch.Run(t.Context(), frozen{clock.Fixed{T: now}}, s)
	return s.side.Code
}

func TestBatchProducerClaimDisconnectEpoch(t *testing.T) {
	f := seed(t)
	if code := f.run(t); code != 1000 {
		t.Fatalf("close %d", code)
	}
	f.epoch(t, "4")
	state := get[row](f.read(t, f.conv), field)
	if state["phase"] != "disconnected" || state["drained"] != true || state["token"] != f.token ||
		!get[time.Time](state, "deadline_at").Equal(now.Add(time.Minute)) {
		t.Fatalf("producer %v", state)
	}
	if job := f.read(t, f.job); job["dispatch_generation"] != int64(2) || !get[time.Time](job, "due_at").Equal(now.Add(time.Minute)) {
		t.Fatalf("wake %v", job)
	}
}

func TestBatchPythonAndGoResumeOneAnother(t *testing.T) {
	python := os.Getenv("LISTEND_TEST_PYTHON")
	if python == "" {
		t.Skip("set LISTEND_TEST_PYTHON to the backend Python 3.11 interpreter")
	}
	f := seed(t)
	if code := f.run(t); code != 1000 {
		t.Fatalf("first close %d", code)
	}
	project := strings.Split(f.Raw.Doc("a/b").Path, "/")[1]
	cmd := exec.CommandContext(t.Context(), python, "testdata/parity.py", project, f.binding.Owner)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("Python parity %v\n%s", err, out)
	}
	next, err := New(f.binding, f.Store, f.redis, f.clock, f.missed)
	if err != nil {
		t.Fatal(err)
	}
	f.Producer = next
	if code := f.run(t); code != 1000 {
		t.Fatalf("resume close %d", code)
	}
	f.epoch(t, "8")
}

func TestBatchProducerRefusesStaleAndPrivateRows(t *testing.T) {
	for _, key := range []string{"deleted", "migration", "privacy", "tombstone", "stale", "expired", "missing_wake", "unowned", "other_device", "active", "midnight", "preview", "invalid_span", "missing_end"} {
		t.Run(key, func(t *testing.T) {
			f := seed(t)
			c := f.read(t, f.conv)
			switch key {
			case "deleted":
				f.Mark(t, f.binding.Owner, row{"wipe_status": "pending"})
			case "migration":
				f.set(t, f.user, row{"private_cloud_sync_enabled": true, "migration_status": "running"})
			case "privacy":
				f.set(t, f.privacy, row{"generation": 4})
			case "tombstone":
				f.set(t, f.user+"/deleted_conversations/c", row{"deleted": true})
			case "stale":
				f.set(t, f.session, row{"listen_producer_token": "other"})
			case "expired":
				get[row](c, field)["deadline_at"] = now
			case "missing_wake":
				f.set(t, f.job, row{"status": "quiet_done"})
			case "unowned":
				c["record_lane_owner"] = "other"
			case "other_device":
				c["client_device_id"] = "another"
			case "midnight":
				f.set(t, f.user, row{"private_cloud_sync_enabled": true, "time_zone": "Pacific/Tarawa"})
			case "invalid_span":
				c["recorded_end"] = now.Add(-time.Hour)
			case "missing_end":
				delete(c, "recorded_end")
			case "preview":
				get[row](c, "external_data")["listen_preview_batch_custody"] = true
			case "active":
				get[row](c, field)["phase"] = "active"
			}
			f.set(t, f.conv, c)
			want := uint16(1008)
			if key == "deleted" {
				want = 4005
			}
			if code := f.run(t); code != want {
				t.Fatalf("close %d, want %d", code, want)
			}
			f.epoch(t, "2")
			if get[row](f.read(t, f.conv), field)["token"] != "old" {
				t.Fatal("refusal replaced producer")
			}
		})
	}
}

func TestBatchProducerRevokedDuringSeal(t *testing.T) {
	f := seed(t)
	s := &peer{token: f.token, onSeal: func() {
		f.set(t, f.privacy, row{"generation": 4, "purging": true})
	}}
	batch := listen.Batch{Producer: f.Producer, Sink: s, Audio: listen.EdgeAudio{Decoder: s, Rate: 16000}, Opening: []byte("{}")}
	batch.Run(t.Context(), frozen{clock.Fixed{T: now}}, s)
	state := get[row](f.read(t, f.conv), field)
	if s.side.Code != 1008 || state["phase"] != "active" || state["drained"] != false || f.read(t, f.job)["dispatch_generation"] != int64(1) {
		t.Fatalf("revoked session published a drain: %v %v", s.side, state)
	}
	f.epoch(t, "4")
}

func TestBatchMissingPrivacyRequiresZeroGeneration(t *testing.T) {
	f := seedWithPrivacy(t, false)
	if code := f.run(t); code != 1008 {
		t.Fatalf("missing generation accepted as 3: %d", code)
	}
	f.binding.Generation = 0
	if code := f.run(t); code != 1000 {
		t.Fatalf("missing generation refused as 0: %d", code)
	}
}

func TestBatchTypedSpeechBoundsQuietEvenWhenAudioIsRecent(t *testing.T) {
	f := seed(t)
	c := f.read(t, f.conv)
	// A stamped point is older than finished_at and the committed audio.
	start := now.Add(-100 * time.Second)
	c["started_at"], c["recorded_start"], c["recorded_end"] = start, start, start
	get[row](c, field)["boundary_at"] = start.Add(4 * time.Hour)
	f.set(t, f.conv, c)
	if code := f.run(t); code != 1000 {
		t.Fatalf("typed point refused: %d", code)
	}
	producer := get[row](f.read(t, f.conv), field)
	if !get[time.Time](producer, "deadline_at").Equal(start.Add(f.binding.Timeout)) {
		t.Fatalf("processing time extended quiet: %v", producer)
	}
}

func (*peer) Events(listen.Session) [][]byte { return nil }

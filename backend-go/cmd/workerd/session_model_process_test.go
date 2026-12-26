package main

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math/rand/v2"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// TestRecordingWorker runs the publisher and promoter in a fresh process. Only
// the parent owns migrations and fixtures, so SIGKILL cannot skip their cleanup.
func TestRecordingWorker(t *testing.T) {
	if os.Args[len(os.Args)-1] != "recording-child" {
		return
	}
	ctx := t.Context()
	in := json.NewDecoder(os.Stdin)
	var cfg struct {
		URL     string `json:"URL"`
		Project string `json:"Project"`
		Host    string `json:"Host"`
		Role    string `json:"Role"`
	}
	if err := in.Decode(&cfg); err != nil || cfg.Host == "" || !strings.HasPrefix(cfg.Project, "demo-") {
		t.Fatalf("child configuration: %v", err)
	}
	barrier := func() {
		fmt.Println("ready")
		var resume bool
		if err := in.Decode(&resume); err != nil {
			panic(err)
		}
	}

	// A successful commit has released Firestore locks. SQL still owes the acknowledgement.
	docs, err := docstore.Open(ctx, docstore.Config{Project: cfg.Project, Emulator: cfg.Host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return cfg.Role == "first" },
		Read:    func(string, string, string, int) {},
		Write: func(collection, _, _ string) {
			if collection == "users/conversations" {
				barrier()
			}
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	q, err := queue.Open(ctx, cfg.URL, queuetest.Policy(), nil, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer q.Close()
	pool, err := pgxpool.New(ctx, cfg.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	w := batchconv.SessionWriter{Docs: docs, Codec: crypt.New(partsSecret), Clock: clock.System{}}
	store := sessionstore.New(pool, q)
	store.NativeDocs = docs
	worker := sessionRuntime{store: store, privacy: sessionprivacy.New(pool), writer: w, nativeRecord: true,
		gpu: sessionGPU{queue: q, store: store}, records: &recordPublisher{writer: batchconv.RecordWriter{SessionWriter: w}}}
	if cfg.Role == "race" || cfg.Role == "competitor" {
		barrier()
	}
	for i := range 4 {
		if err = worker.publish(ctx); err != nil {
			t.Fatal(err)
		}
		if cfg.Role == "peer" && i == 0 {
			barrier()
		}
		if err = worker.promote(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if cfg.Role == "first" || cfg.Role == "race" {
		barrier()
	}
}

func recordingChild(t *testing.T, f *recordFixture, host, role string) (*exec.Cmd, io.Writer) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	t.Cleanup(cancel)
	executable, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(ctx, executable, "-test.run=^TestRecordingWorker$", "--", "recording-child")
	cmd.Env = []string{"GORACE=atexit_sleep_ms=0"}
	cmd.Stderr = os.Stderr
	input, err := cmd.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if cmd.ProcessState == nil {
			cancel()
			if waitErr := cmd.Wait(); waitErr != nil {
				t.Log(waitErr)
			}
		}
	})
	project := strings.Split(f.db.Raw.Collection("users").Doc(f.uid).Path, "/")[1]
	if err = json.NewEncoder(input).Encode(map[string]string{"URL": f.pool.Config().ConnString(), "Project": project, "Host": host, "Role": role}); err != nil {
		t.Fatal(err)
	}
	if role != "restart" {
		reader := bufio.NewReader(out)
		line, readErr := reader.ReadString('\n')
		if readErr != nil || line != "ready\n" {
			t.Fatalf("%s barrier: %q %v", role, line, readErr)
		}
	}
	return cmd, input
}

func TestRecordingModelNative(t *testing.T) {
	for _, seed := range []uint64{14, 15, 25, 27} {
		level := "standard"
		if seed == 15 || seed == 27 {
			level = "enhanced"
		}
		t.Run(fmt.Sprint(seed), func(t *testing.T) {
			host := os.Getenv(docstoretest.HostEnv)
			f := openRecordFixture(t, nil)
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Set(t.Context(), map[string]any{"data_protection_level": level}); err != nil {
				t.Fatal(err)
			}
			f.edit("recording", map[string]any{"data_protection_level": level, "v3_quiet_repair": true})
			wire := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish})
			if seed == 25 || seed == 27 {
				f.edit("recording", map[string]any{"finished_at": time.Unix(recordCapture+14, 0).UTC()})
				next := wire.Chunks[0]
				next.Capture += 8
				wire.Chunks = append(wire.Chunks, next)
			}
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admission %d", code)
			}
			f.settle()
			crashPublisher(t, f, host, level, seed)
			state := f.state()
			if !state.finished || state.dirty || state.flushed != state.revision || !f.summaryDue() {
				t.Fatalf("promotion after restart: %+v", state)
			}
			doc := f.recording()
			_, compressed := doc["transcript_segments"].([]byte)
			_, sealed := doc["transcript_segments"].(string)
			if doc["data_protection_level"] != level || doc["transcript_segments_compressed"] != true || (level == "standard" && !compressed) || (level == "enhanced" && !sealed) {
				t.Fatalf("unexpected %s transcript format %T", level, doc["transcript_segments"])
			}
			if doc["sync_batch_session_progress"] != nil {
				t.Fatal("completed recording retained a partial marker")
			}
			if doc["sync_content_revision"] != int64(3+len(wire.Chunks)) || doc["record_projection_revision"] != int64(len(wire.Chunks)) || doc["v3_quiet_repair"] != false {
				t.Fatalf("native revision=%v quiet=%v", doc["sync_content_revision"], doc["v3_quiet_repair"])
			}
			b := partsBench{db: f.db, writer: f.runtime.writer}
			rows := b.read(t, session.Session{UID: f.uid, ConversationID: "recording"})
			if len(rows) != len(wire.Chunks) {
				t.Fatal("native replay segment count")
			}
			for _, line := range rows {
				if as[map[string]any](t, line)["text"] != "Batch words." {
					t.Fatal("native replay transcript mismatch")
				}
			}
		})
	}
}

func crashPublisher(t *testing.T, f *recordFixture, host, level string, seed uint64) {
	t.Helper()
	role, other := "first", "peer"
	if seed == 27 {
		role, other = "race", "competitor"
	}
	first, goFirst := recordingChild(t, f, host, role)
	if !f.state().dirty || (seed != 27 && f.recording()["sync_content_revision"] != int64(4)) {
		t.Fatal("worker did not pause between document and SQL commits")
	}
	peer, goPeer := recordingChild(t, f, host, other)
	delay := time.Duration(rand.New(rand.NewPCG(seed, 3)).IntN(6000)) * time.Microsecond
	t.Logf("seed=%d level=%s kill delay=%v", seed, level, delay)
	if seed == 15 || seed == 27 {
		if err := json.NewEncoder(goFirst).Encode(true); err != nil {
			t.Fatal(err)
		}
	}
	if seed == 27 {
		if err := json.NewEncoder(goPeer).Encode(true); err != nil {
			t.Fatal(err)
		}
	}
	time.Sleep(delay)
	if err := first.Process.Kill(); err != nil {
		t.Fatal(err)
	}
	if err := first.Wait(); err == nil || first.ProcessState.ExitCode() != -1 {
		t.Fatalf("process not killed: %v", err)
	}
	restart, _ := recordingChild(t, f, host, "restart")
	if seed != 27 {
		if err := json.NewEncoder(goPeer).Encode(true); err != nil {
			t.Fatal(err)
		}
	}
	for _, cmd := range []*exec.Cmd{peer, restart} {
		if err := cmd.Wait(); err != nil {
			t.Fatal(err)
		}
	}
}

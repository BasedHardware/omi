package apidreplay

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type receiptCase struct {
	Given struct {
		Env       map[string]string `json:"env"`
		Media     map[string]string `json:"media"`
		Providers []struct {
			Lane  string `json:"lane"`
			Match struct {
				Path  string            `json:"path"`
				Query map[string]string `json:"query"`
			} `json:"match"`
			Respond struct {
				JSON  json.RawMessage `json:"json"`
				Bytes []byte          `json:"base64"`
			} `json:"respond"`
		} `json:"providers"`
	} `json:"given"`
	Then struct {
		Effects []struct {
			Lane   string `json:"lane"`
			Path   string `json:"path"`
			Digest string `json:"body_sha256"`
		} `json:"effects"`
	} `json:"then"`
}

func (f receiptCase) server(t *testing.T, onMedia func()) *httptest.Server {
	t.Helper()
	var mu sync.Mutex
	var calls, want []string
	for _, effect := range f.Then.Effects {
		if effect.Lane == "sync.intake" {
			continue
		}
		want = append(want, effect.Lane+" "+effect.Path)
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		path := r.URL.EscapedPath()
		if r.URL.Query().Get("alt") == "media" {
			path = "/download" + path
			if onMedia != nil {
				onMedia()
			}
		}
		for _, row := range f.Given.Providers {
			if row.Match.Path != path || r.Method != http.MethodGet {
				continue
			}
			for key, value := range row.Match.Query {
				if r.URL.Query().Get(key) != value {
					t.Errorf("%s query mismatch", key)
				}
			}
			calls = append(calls, row.Lane+" "+path)
			body := row.Respond.JSON
			if row.Respond.Bytes != nil {
				body = row.Respond.Bytes
			}
			if row.Lane == "receipt.download" {
				name := strings.TrimPrefix(r.URL.Path, "/storage/v1/b/demo-receipt/o/")
				body = []byte(f.Given.Media[name])
			}
			if _, err := w.Write(body); err != nil {
				t.Error(err)
			}
			return
		}
		t.Errorf("unexpected storage request %s", path)
		w.WriteHeader(http.StatusNotFound)
	}))
	t.Cleanup(func() {
		srv.Close()
		if !slices.Equal(calls, want) {
			t.Errorf("storage calls %v, Python %v", calls, want)
		}
	})
	return srv
}

func TestCaptureReceipts(t *testing.T) {
	replay(t, "testdata/capture-receipts", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		reader, _ := receiptReader(t, e)
		return synchttp.CaptureReceiptsUnit(captureCache(e), reader, true)
	}, func(deps *apitest.Deps) { deps.Limiter = synchttp.InlineCoverage{Limiter: deps.Limiter} })
}

func TestHeldAudio(t *testing.T) {
	replay(t, "testdata/held-audio", heldAudioUnit)
}

func TestHeldAudioOpus(t *testing.T) {
	if opusdec.Version() == "" {
		t.Skip("requires -tags libopus")
	}
	replay(t, "testdata/held-opus", heldAudioUnit)
}

func heldAudioUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	var f receiptCase
	if err := json.Unmarshal(e.Case, &f); err != nil {
		t.Fatal(err)
	}
	srv := f.server(t, nil)
	client, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	cfg := f.Given.Env
	stage := cfg["OMI_ENV_STAGE"]
	t.Setenv("BUCKET_PRIVATE_CLOUD_SYNC", cfg["BUCKET_PRIVATE_CLOUD_SYNC"])
	reader := heldwire.NewReader(e.Docs, func() (*gcs.ObjectsService, error) { return client.Objects, nil }, crypt.New(cfg["ENCRYPTION_SECRET"]), cfg["BUCKET_BATCH_PIPELINE"], "batch_pipeline_"+cfg["OMI_ENV_STAGE"])
	return synchttp.HeldAudio(stage, reader)
}

func TestHeldAudioRechecksSource(t *testing.T) {
	const uid = "uid-test-held"
	db := docstoretest.Open(t)
	raw, err := os.ReadFile("testdata/held-audio/synchttp-held-audio-one.json")
	if err != nil {
		t.Fatal(err)
	}
	var f receiptCase
	if err = json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	cfg := f.Given.Env
	var obj gcs.Object
	if err = json.Unmarshal(f.Given.Providers[0].Respond.JSON, &obj); err != nil {
		t.Fatal(err)
	}
	ctx := t.Context()
	for path, row := range map[string]map[string]any{
		"users/" + uid:              {"data_protection_level": "enhanced"},
		"batch_pipeline_dev_jobs/s": {"owner_id": uid, "state": "allowance_held", "conversation_id": "c", "capture_at": 100.0, "duration_seconds": 0.001, "privacy_generation": 0, "priority": 0, "audio_uri": "gs://" + obj.Bucket + "/" + obj.Name + "#7"},
	} {
		if _, err = db.Raw.Doc(path).Set(ctx, row); err != nil {
			t.Fatal(err)
		}
	}
	srv := f.server(t, func() {
		if _, e := db.Raw.Doc("users/"+uid+"/conversations/c").Set(ctx, map[string]any{"deleted": true}); e != nil {
			t.Error(e)
		}
	})
	client, err := gcs.NewService(ctx, option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("BUCKET_PRIVATE_CLOUD_SYNC", cfg["BUCKET_PRIVATE_CLOUD_SYNC"])
	reader := heldwire.NewReader(db.Store, func() (*gcs.ObjectsService, error) { return client.Objects, nil }, crypt.New(cfg["ENCRYPTION_SECRET"]), cfg["BUCKET_BATCH_PIPELINE"], "batch_pipeline_"+cfg["OMI_ENV_STAGE"])
	body, err := reader(ctx, apitest.CallForTest(t, uid), "s")
	if err != nil || body != nil {
		t.Fatalf("read %d bytes, err %v", len(body), err)
	}
}

func receiptReader(t *testing.T, e env) (syncstore.Receipts, receiptCase) {
	t.Helper()
	var f receiptCase
	if err := json.Unmarshal(e.Case, &f); err != nil {
		t.Fatal(err)
	}
	percent, err := strconv.ParseFloat(f.Given.Env["AUDIO_CUSTODY_FRAMED_PERCENT"], 64)
	if err != nil {
		t.Fatal(err)
	}
	srv := f.server(t, nil)
	client, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	reader := syncstore.Receipts{Docs: e.Docs, Objects: client.Objects, Bucket: f.Given.Env["BUCKET_PRIVATE_CLOUD_SYNC"], Codec: crypt.New("synthetic-test-key-0123456789abcdef"), FramedPercent: percent, Gate: syncreceipts.Gate{}}

	return reader, f
}

// The control is an independent Python request to the existing full-file
// endpoint. Compare its downstream effects plus Go's local writes to Python's
// single sparse request, including the global refused-owners sorted set.
func intakeControl(t *testing.T) *outcome {
	t.Helper()
	raw, err := os.ReadFile("testdata/capture-intake/synchttp-capture-intake-standby.json")
	if err != nil {
		t.Fatal(err)
	}
	var control parityCase
	if err = json.Unmarshal(raw, &control); err != nil {
		t.Fatal(err)
	}
	return control.Then
}

func TestCaptureUpload(t *testing.T) {
	dir := t.TempDir()
	replay(t, "testdata/capture-upload", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		reader, f := receiptReader(t, e)
		var name, digest string
		for _, call := range f.Then.Effects {
			if call.Lane == "sync.intake" {
				name, digest = call.Path, call.Digest
			}
		}
		t.Cleanup(func() {
			if name != "" {
				t.Errorf("missing intake of %s", name)
			}
		})
		return synchttp.CaptureUploadUnit(synchttp.Ports{Cache: captureCache(e), Clock: e.Clock}, reader.Recover, func(_ context.Context, _ apix.Call, filename string, data []byte) error {
			if filename != name || fmt.Sprintf("%x", sha256.Sum256(data)) != digest || f.Given.Env["SYNC_LEDGER_FENCE_MODE"] != "standby" {
				t.Errorf("unexpected intake of %s (%d bytes)", filename, len(data))
			}
			name = ""
			return nil
		})
	}, func(d *apitest.Deps) {
		d.Limiter = synchttp.InlineCoverage{Limiter: d.Limiter}
		d.UploadProxy = &apix.UploadProxy{
			Candidate: func(*http.Request) bool { return true },
			Scratch:   func() (apix.UploadScratch, error) { return os.CreateTemp(dir, "capture") },
			Handler: http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				control := intakeControl(t)
				for k, v := range control.Headers {
					w.Header().Set(k, v)
				}
				w.Header().Set("X-Test-Intake", "standby")
				w.WriteHeader(control.Status)
				if err := json.NewEncoder(w).Encode(control.Body); err != nil {
					t.Error(err)
				}
			}),
		}
	})
}

func TestCaptureUploadRechecksAccess(t *testing.T) {
	const uid = "uid-test-receipt"
	db := docstoretest.Open(t)
	ctx := t.Context()
	raw, err := os.ReadFile("testdata/capture-upload/synchttp-capture-upload-one.json")
	if err != nil {
		t.Fatal(err)
	}
	var f receiptCase
	var c parityCase
	if err = json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	req := request(t, c)
	var q synchttp.Sparse
	if err = json.Unmarshal([]byte(req.Header.Get("X-Omi-Shared-Receipt")), &q); err != nil {
		t.Fatal(err)
	}
	reader, err := req.MultipartReader()
	if err != nil {
		t.Fatal(err)
	}
	part, err := reader.NextPart()
	if err != nil {
		t.Fatal(err)
	}
	wire, err := io.ReadAll(part)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = db.Raw.Doc("users/"+uid).Set(ctx, map[string]any{"name": "test"}); err != nil {
		t.Fatal(err)
	}
	srv := f.server(t, func() {
		if _, e := db.Raw.Doc("users/"+uid+"/deleted_conversations/"+q.Conversation).Set(ctx, map[string]any{"deleted": true}); e != nil {
			t.Error(e)
		}
	})
	client, err := gcs.NewService(ctx, option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	receipt := syncstore.Receipts{Docs: db.Store, Objects: client.Objects, Bucket: f.Given.Env["BUCKET_PRIVATE_CLOUD_SYNC"], Codec: crypt.New("synthetic-test-key-0123456789abcdef"), FramedPercent: 100}
	body, err := receipt.Recover(ctx, apitest.CallForTest(t, uid), q, wire)
	if body != nil || !errors.Is(err, synchttp.ErrPrivacyBlocked) {
		t.Fatalf("reconstruction returned %d bytes and %v", len(body), err)
	}
}

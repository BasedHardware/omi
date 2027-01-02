package apidreplay

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"slices"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The control is an independent Python request to the existing full-file
// endpoint. Compare its downstream effects plus Go's local writes to Python's
// single sparse request, including the global refused-owners sorted set.
func intakeControl(t *testing.T, raw []byte) *parityCase {
	t.Helper()
	var sparse receiptCase
	var c parityCase
	if err := json.Unmarshal(raw, &sparse); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	name := strings.TrimPrefix(c.ID, "synchttp-capture-upload-")
	// FastAPI resolves expand_upload before endpoint query validation.
	// Invalid offsets never reach prepare_sync_uploads on either path.
	if name != "bad-offset" {
		if len(sparse.Then.Effects) == 0 || sparse.Then.Effects[len(sparse.Then.Effects)-1].Lane != "sync.intake" {
			return nil
		}
		sparse.Then.Effects = sparse.Then.Effects[len(sparse.Then.Effects)-1:]
	} else {
		sparse.Then.Effects = nil
	}
	switch name {
	case "retry", "offsets", "session", "repair", "legacy", "completed", "bad-offset":
	default:
		name = "standby"
	}
	data, err := os.ReadFile(unpackCases(t, "capture-intake") + "/synchttp-capture-intake-" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var full receiptCase
	if err = json.Unmarshal(data, &full); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(full.Then.Effects, sparse.Then.Effects) {
		t.Fatal("full file and sparse intake differ")
	}
	var control parityCase
	if err = json.Unmarshal(data, &control); err != nil {
		t.Fatal(err)
	}
	if len(control.Then.FirestoreAfter) != 0 || !slices.Equal(control.When.Query, c.When.Query) || control.Given.Variables["SYNC_LEDGER_FENCE_MODE"] != c.Given.Variables["SYNC_LEDGER_FENCE_MODE"] {
		t.Fatal("incompatible full file control")
	}
	return &control
}

func TestCaptureUpload(t *testing.T) {
	dir := t.TempDir()
	var control *outcome
	replaySerial(t, unpackCases(t, "capture-upload"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		var f parityCase
		if err := json.Unmarshal(e.Raw, &f); err != nil {
			t.Fatal(err)
		}
		if strings.HasSuffix(f.ID, "-flac") {
			needFLAC(t)
		}
		reader := receiptReader(t, e)
		control = nil
		expected := intakeControl(t, e.Raw)
		t.Cleanup(func() {
			if expected != nil || control != nil {
				t.Error("missing intake")
			}
		})
		return synchttp.CaptureUploadUnit(synchttp.Ports{Cache: captureCache(e), Clock: e.Clock}, reader.Recover, func(_ context.Context, _ apix.Call, filename string, data []byte) error {
			if expected == nil {
				t.Fatal("unexpected submission")
			}
			reader, err := request(t, *expected).MultipartReader()
			if err != nil {
				t.Fatal(err)
			}
			part, err := reader.NextPart()
			if err != nil {
				t.Fatal(err)
			}
			body, err := io.ReadAll(part)
			if err != nil || part.FileName() != filename || !bytes.Equal(body, data) {
				t.Fatal("submitted bytes differ from Python control")
			}
			control = expected.Then
			expected = nil
			return nil
		})
	}, func(d *apitest.Deps) {
		d.Limiter = synchttp.InlineCoverage{Limiter: d.Limiter}
		d.UploadProxy = &apix.UploadProxy{
			Candidate: func(*http.Request) bool { return true },
			Scratch:   func() (apix.UploadScratch, error) { return os.CreateTemp(dir, "capture") },
			Handler: http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				if control == nil {
					t.Error("unexpected forward")
					return
				}
				defer func() { control = nil }()
				for k, v := range control.Headers {
					w.Header().Set(k, v)
				}

				w.WriteHeader(control.Status)
				if err := json.NewEncoder(w).Encode(control.Body); err != nil {
					t.Error(err)
				}
			}),
		}
	})
}

func TestCaptureUploadRechecksAccess(t *testing.T) {
	t.Parallel()
	const uid = "uid-test-receipt"
	db := docstoretest.Open(t)
	ctx := t.Context()
	raw, err := os.ReadFile(unpackCases(t, "capture-upload") + "/synchttp-capture-upload-one.json")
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

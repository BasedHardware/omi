package apidreplay

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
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
				Bytes []byte          `json:"base64"`
				JSON  json.RawMessage `json:"json"`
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
	match:
		for _, row := range f.Given.Providers {
			if row.Match.Path != path || r.Method != http.MethodGet {
				continue
			}
			for key, value := range row.Match.Query {
				if r.URL.Query().Get(key) != value {
					continue match
				}
			}
			calls = append(calls, row.Lane+" "+path)
			body := row.Respond.JSON
			if row.Respond.Bytes != nil {
				body = row.Respond.Bytes
			} else if row.Lane == "receipt.download" {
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
	t.Parallel()
	replay(t, unpackCases(t, "capture-receipts"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		reader := receiptReader(t, e)
		return synchttp.CaptureReceiptsUnit(captureCache(e), reader, true)
	}, func(deps *apitest.Deps) { deps.Limiter = synchttp.InlineCoverage{Limiter: deps.Limiter} })
}

func receiptReader(t *testing.T, e env) syncstore.Receipts {
	t.Helper()
	var f receiptCase
	if err := json.Unmarshal(e.Raw, &f); err != nil {
		t.Fatal(err)
	}
	percent := captureconfig.FramedPercent(func(k string) (string, bool) { v, ok := f.Given.Env[k]; return v, ok })
	srv := f.server(t, nil)
	client, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	reader := syncstore.Receipts{Docs: e.Docs, Objects: client.Objects, Bucket: f.Given.Env["BUCKET_PRIVATE_CLOUD_SYNC"], Codec: crypt.New("synthetic-test-key-0123456789abcdef"), FramedPercent: percent, Gate: syncreceipts.Gate{}}

	return reader
}

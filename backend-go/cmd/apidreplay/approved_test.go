package apidreplay

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gcsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const frameBucket = "test-screenshots"

type frameCase struct {
	Remove *string        `json:"remove"`
	Name   string         `json:"name"`
	Docs   map[string]int `json:"docs"`
	Auth   bool           `json:"auth"`
	Share  *bool          `json:"share"`
	TTL    int            `json:"ttl"`
	Result int            `json:"result"`
}

type frameResult struct {
	outcome
	Signs   [][]string `json:"signs"`
	Deletes []string   `json:"deletes"`
}

func (r frameResult) server(t *testing.T, uid string) string {
	t.Helper()
	var mu sync.Mutex
	var signs [][]string
	var deletes []string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		if req.Header.Get("Authorization") != "Bearer test" {
			t.Error("unexpected auth")
		}
		switch req.Method {
		case http.MethodPost:
			if req.URL.Path != "/v1/projects/-/serviceAccounts/local@example.test:signBlob" {
				t.Error(req.URL.Path)
			}
			var payload struct {
				Bytes []byte `json:"payload"`
			}
			if err := json.NewDecoder(req.Body).Decode(&payload); err != nil {
				t.Error(err)
			}
			lines := strings.Split(string(payload.Bytes), "\n")
			if len(lines) != 4 || len(lines[3]) != 64 {
				t.Error("malformed signing request")
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			signs = append(signs, lines[:3])
			if err := json.NewEncoder(w).Encode(map[string][]byte{"signedBlob": []byte("local")}); err != nil {
				t.Error(err)
			}
		case http.MethodDelete:
			deletes = append(deletes, strings.ReplaceAll(req.URL.Path, uid, caseUID))
			if strings.Contains(req.URL.Path, "deny") {
				w.WriteHeader(http.StatusForbidden)
				return
			}
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Error("unexpected method")
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if len(signs) != len(r.Signs) || len(signs) > 0 && !same(t, signs, r.Signs) || !slices.Equal(deletes, r.Deletes) {
			t.Errorf("signs %v deletes %v, Python %v %v", signs, deletes, r.Signs, r.Deletes)
		}
	})
	return server.URL
}

func (row frameCase) mount(result frameResult) build {
	return func(t *testing.T, e env) apix.Unit {
		t.Helper()
		uid := e.Variables["owner"]
		endpoint := cloudhttp.Config{HTTP: http.DefaultClient, BaseURL: result.server(t, uid), Timeout: time.Second * 5}
		cfg := gcsstore.Config{Bucket: frameBucket, Email: "local@example.test", Clock: e.Clock, Token: func(context.Context) (string, error) { return "test", nil }, Endpoint: endpoint}
		store, err := gcsstore.NewWithIAM(cfg, endpoint)
		if err != nil {
			t.Fatal(err)
		}
		if row.TTL > 0 {
			if err = e.Redis.SetEX(t.Context(), "urls:"+uid+"/note/a.jpg", "cache-content", time.Duration(row.TTL)*time.Second); err != nil {
				t.Fatal(err)
			}
			if err = e.Redis.SetEX(t.Context(), "urls:"+uid+"/note/a_thumb.jpg", "cache-thumb", 1800*time.Second); err != nil {
				t.Fatal(err)
			}
		}
		remove := func(ctx context.Context, target, path string) error {
			other := cfg
			other.Bucket = target
			bucket, openErr := gcsstore.NewWithIAM(other, endpoint)
			if openErr != nil {
				return openErr
			}
			return bucket.DeleteObject(ctx, path)
		}
		approved := &screenframestore.Approved{SignURL: store.SignGET, Remove: remove, Cache: e.Redis, Clock: e.Clock}
		s := screenframestore.Store{Codec: crypt.New(frameTestSecret), Docs: e.Docs, Redis: e.Redis, Clock: e.Clock, Approved: approved}
		return screenframes.WithOwnerStorage(screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, NewID: rand.Text}, frameBucket, approved)
	}
}

func TestApprovedFrames(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	redis := redistest.Open(t, os.Getenv)
	raw, err := os.ReadFile("../../internal/api/screenframes/testdata/approved.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		URLs      []string          `json:"urls"`
		Rows      []frameCase       `json:"rows"`
		Results   []frameResult     `json:"results"`
		Documents []json.RawMessage `json:"documents"`
	}
	if err = json.Unmarshal(raw, &v); err != nil || len(v.Rows) != 59 {
		t.Fatalf("cases %d: %v", len(v.Rows), err)
	}
	var pairs []string
	for i, url := range v.URLs {
		pairs = append(pairs, `"$url-`+strconv.Itoa(i)+`"`, compact(t, url))
	}
	expand := strings.NewReplacer(pairs...)
	for _, row := range v.Rows {
		t.Run(row.Name, func(t *testing.T) {
			result := v.Results[row.Result]
			c := parityCase{Then: &result.outcome}
			c.Given.Clock = time.UnixMilli(1767323045125).UTC()
			c.Given.Variables = map[string]string{"owner": caseUID}
			c.Given.Firestore = map[string]json.RawMessage{}
			for path, index := range row.Docs {
				c.Given.Firestore[path] = v.Documents[index]
			}
			c.When.Method = "GET"
			c.When.Path = "/v1/conversations/note/screenshots"
			if row.Auth {
				c.When.Headers = [][2]string{{"Authorization", "Bearer " + apitest.TestAdminKey + caseUID}}
			}
			if row.Remove != nil {
				c.When.Method = "DELETE"
				c.When.Path += *row.Remove
			}
			if row.Share != nil {
				c.When.Method = "PATCH"
				c.When.Path = "/v1/conversations/note/screenshot-sharing"
				c.When.JSON = json.RawMessage(compact(t, map[string]bool{"enabled": *row.Share}))
			}
			replayOne(t, "", host, redis, []byte(expand.Replace(compact(t, c))), row.mount(result), nil)
		})
	}
}

const frameTestSecret = "test-encryption-secret-for-e2e-testing-32chars!"

func frameCaptions(t *testing.T, changes any, owner string) {
	t.Helper()
	for path, doc := range asObject(changes) {
		if !strings.Contains(path, "/screen_frames/") {
			continue
		}
		fields := asObject(asObject(doc)["fields"])
		if asObject(fields["data_protection_level"])["stringValue"] != "enhanced" {
			continue
		}
		caption := asObject(fields["caption"])
		if raw, ok := caption["stringValue"].(string); ok {
			plain, err := crypt.New(frameTestSecret).Open(owner, raw)
			if err != nil {
				t.Fatal(err)
			}
			caption["stringValue"] = string(plain)
		}
	}
}

package apidreplay

import (
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type betaVector struct {
	Cached    map[string]string `json:"cached"`
	Down      bool              `json:"down"`
	Path      string            `json:"path"`
	Name      string            `json:"name"`
	Providers int               `json:"providers"`
	Calls     int               `json:"calls"`
	Headers   int               `json:"headers"`
	Body      int               `json:"body"`
	Docs      int               `json:"docs"`
	Result    int               `json:"result"`
}

type betaFixtures struct {
	Assets    []string          `json:"assets"`
	Calls     [][]string        `json:"calls"`
	Providers []map[string]int  `json:"providers"`
	Headers   [][][2]string     `json:"headers"`
	Body      []json.RawMessage `json:"body"`
	Docs      []map[string]int  `json:"docs"`
	Paths     []string          `json:"paths"`
	Cases     []betaVector      `json:"cases"`
	Documents []json.RawMessage `json:"documents"`
	Payloads  []struct {
		Status int    `json:"status"`
		Text   string `json:"text"`
	} `json:"payloads"`
	Outcomes []struct {
		outcome
		Deleted []string       `json:"deleted"`
		Written map[string]any `json:"written"`
	} `json:"outcomes"`
}

func (v betaFixtures) expand(t *testing.T, row betaVector) []byte {
	t.Helper()
	result := v.Outcomes[row.Result]
	c := parityCase{Then: &result.outcome}
	c.Given.Clock = time.Date(2026, 12, 26, 3, 4, 5, 125000000, time.UTC)
	c.Given.Variables = map[string]string{"namespace": caseUID}
	c.Given.Firestore = map[string]json.RawMessage{}
	for path, index := range v.Docs[row.Docs] {
		c.Given.Firestore[path] = v.Documents[index]
	}
	key := func(path string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(caseUID+path)) }
	c.Given.Redis = map[string]string{}
	for _, path := range v.Paths {
		c.Given.Redis[key(path)] = "cached"
	}
	for path, value := range row.Cached {
		c.Given.Redis[key(path)] = value
	}
	c.Given.RedisDown = row.Down
	c.Then.RedisChanged = map[string]any{}
	for _, path := range result.Deleted {
		c.Then.RedisChanged[key(path)] = nil
	}
	for path, entry := range result.Written {
		c.Then.RedisChanged[key(path)] = entry
	}
	c.When.Method = "POST"
	c.When.Path = row.Path
	c.When.Headers = v.Headers[row.Headers]
	c.When.JSON = v.Body[row.Body]
	raw, err := json.Marshal(c)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

type localEvidence struct{ url *url.URL }

func (l localEvidence) RoundTrip(req *http.Request) (*http.Response, error) {
	clone := req.Clone(req.Context())
	clone.URL.Scheme = l.url.Scheme
	clone.URL.Host = l.url.Host
	return http.DefaultTransport.RoundTrip(clone)
}

func (v betaFixtures) source(t *testing.T, row betaVector) *githubreleases.Candidates {
	t.Helper()
	var calls []string
	var mu sync.Mutex
	stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.Header.Get("Authorization") != "Bearer local-github" {
			t.Error("unexpected GitHub request")
		}
		mu.Lock()
		calls = append(calls, r.URL.Path)
		mu.Unlock()
		index, ok := v.Providers[row.Providers][r.URL.Path]
		if !ok {
			t.Errorf("unexpected GitHub path %s", r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
			return
		}
		reply := v.Payloads[index]
		w.WriteHeader(reply.Status)
		if _, err := w.Write([]byte(reply.Text)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		stub.Close()
		// The two evidence downloads run concurrently.
		if len(calls) >= 5 && row.Path == "/v2/desktop/beta/promote-candidate" {
			slices.Sort(calls[len(calls)-2:])
		}
		expected := v.Calls[row.Calls]
		if !slices.Equal(calls, expected) {
			t.Errorf("calls %v, Python %v", calls, expected)
		}
	})
	target, err := url.Parse(stub.URL)
	if err != nil {
		t.Fatal(err)
	}
	token := "local-github"
	if row.Name == "no_token" || row.Name == "no_token_rollout" {
		token = ""
	}
	return githubreleases.NewCandidates(token, nil, localEvidence{target})
}

func TestDesktopBeta(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	redis := redistest.Open(t, os.Getenv)
	data, err := os.ReadFile("../../internal/api/updates/rules/testdata/beta.json")
	if err != nil {
		t.Fatal(err)
	}
	var v betaFixtures
	if err = json.Unmarshal(data, &v); err != nil || len(v.Cases) != 82 {
		t.Fatalf("beta vectors %d: %v", len(v.Cases), err)
	}
	var pairs []string
	for i, asset := range v.Assets {
		pairs = append(pairs, `"$asset-`+strconv.Itoa(i)+`"`, asset)
	}
	expand := strings.NewReplacer(pairs...)
	for i, reply := range v.Payloads {
		v.Payloads[i].Text = expand.Replace(reply.Text)
	}
	auth := desktopControlAuth(t)
	for _, row := range v.Cases {
		t.Run(row.Name, func(t *testing.T) {
			source := v.source(t, row)
			mount := func(t *testing.T, e env) apix.Unit {
				t.Helper()
				cache, cacheErr := updatesstore.NewPointerCache(e.Redis, e.Clock, e.Variables["namespace"], nil)
				if cacheErr != nil {
					t.Fatal(cacheErr)
				}
				return updates.Control(updatesstore.NewDocuments(e.Docs), updatesstore.NewPublisher(e.Docs, cache), source, e.Clock, "apitest-beta-promotion-token-0123456789abcdef", "")
			}
			replayOne(t, "", host, redis, v.expand(t, row), mount, []mountOption{auth})
		})
	}
}

func betaCacheJSON(t *testing.T, changes map[string]any) {
	t.Helper()
	for key, value := range changes {
		entry, ok := value.(map[string]any)
		if !ok {
			continue
		}
		text, ok := entry["value"].(string)
		if !ok {
			t.Fatalf("unexpected cache value for %s", key)
		}
		var body map[string]any
		if err := json.Unmarshal([]byte(text), &body); err != nil {
			t.Fatal(err)
		}
		entry["value"] = body
	}
}

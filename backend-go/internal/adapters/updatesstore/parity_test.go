package updatesstore_test

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// recordedCase is the part of a parity-case/v1 file (recorded from Python by
// parity/port_goldens) this replay reads.
type recordedCase struct {
	Given struct {
		Providers []struct {
			Match struct {
				Path  string            `json:"path"`
				Query map[string]string `json:"query"`
			} `json:"match"`
			Respond struct {
				Status int             `json:"status"`
				JSON   json.RawMessage `json:"json"`
			} `json:"respond"`
		} `json:"providers"`
		RedisObserve []string `json:"redis_observe"`
	} `json:"given"`
	When struct {
		Method string      `json:"method"`
		Path   string      `json:"path"`
		Query  [][2]string `json:"query"`
	} `json:"when"`
	Then struct {
		Status     int                `json:"status"`
		Body       json.RawMessage    `json:"body"`
		RedisAfter map[string]*string `json:"redis_after"`
	} `json:"then"`
}

// U1 (SCA-9167): GitHub's page 2 fails, nothing is cached and no last-known-good list exists.
// Python serves what page 1 held and caches it for a minute without recording it as last good;
// Go must answer the same and leave the same keys.
func TestAFailedRefreshWithNoLastGoodListReplaysPythonsRecordedAnswer(t *testing.T) {
	data, err := os.ReadFile("../../api/updates/testdata/parity/updates-releases-failed-refresh-no-lkg-serves-what-it-read.json")
	if err != nil {
		t.Fatal(err)
	}
	var c recordedCase
	if err := json.Unmarshal(data, &c); err != nil {
		t.Fatal(err)
	}

	asked := 0
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		asked++
		for _, row := range c.Given.Providers {
			if row.Match.Path != r.URL.Path {
				continue
			}
			matches := true
			for name, value := range row.Match.Query {
				matches = matches && r.URL.Query().Get(name) == value
			}
			if matches {
				w.WriteHeader(row.Respond.Status)
				_, _ = w.Write(row.Respond.JSON)
				return
			}
		}
		w.WriteHeader(599)
	}))
	t.Cleanup(server.Close)

	b := newBench(t)
	github, err := githubreleases.New(githubreleases.Config{Base: server.URL}, safehttp.NewBreakers(clock.System{}), clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(github.Close)
	lists, err := updatesstore.NewReleaseLists(b.redis, github, clock.Fixed{T: now}, b.namespace, nil)
	if err != nil {
		t.Fatal(err)
	}
	unit, err := updates.Unit(updates.Ports{
		Registry: updatesstore.NewDocuments(docstoretest.Open(t).Store), Releases: lists, Pointers: resolver(t, b, &store{}),
		Previews: noPreviews{}, Policies: noPolicy{}, Notices: noNotice{}, Clock: fixed, Mode: updates.PointersPrimary,
	})
	if err != nil {
		t.Fatal(err)
	}
	query := map[string][]string{}
	for _, pair := range c.When.Query {
		query[pair[0]] = append(query[pair[0]], pair[1])
	}
	var out apix.Output
	for _, route := range unit.Routes {
		if route.Method == c.When.Method && route.Pattern == c.When.Path {
			out, err = route.Handle(context.Background(), apitest.CallForTest(t, ""), apix.Input{
				Path: func(string) string { return "" }, Header: func(string) string { return "" },
				Query: func(name string) []string { return query[name] },
			})
		}
	}
	if err != nil {
		t.Fatalf("Go refused what Python answered %d: %v", c.Then.Status, err)
	}
	status := out.Status
	if status == 0 {
		status = 200
	}
	body, _ := json.Marshal(out.Body)
	if status != c.Then.Status || !sameJSON(t, body, c.Then.Body) {
		t.Errorf("Go answered %d %s; Python %d %s", status, body, c.Then.Status, c.Then.Body)
	}
	if asked != 2 {
		t.Errorf("GitHub asked %d times, Python asked twice", asked)
	}
	for _, key := range c.Given.RedisObserve {
		path, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(key, "cache:"))
		if err != nil {
			t.Fatal(err)
		}
		got, ok := b.value(string(path))
		want := c.Then.RedisAfter[key]
		switch {
		case want == nil && ok:
			t.Errorf("%s: Go wrote %.120s; Python left it absent", path, got)
		case want != nil && (!ok || !sameJSON(t, []byte(got), []byte(*want))):
			t.Errorf("%s: Go holds %.120s; Python holds %.120s", path, got, *want)
		case want != nil:
			b.wantTTL(string(path), 60*time.Second) // Python's set_generic_cache(..., ttl=60)
		}
	}
}

func sameJSON(t *testing.T, a, b []byte) bool {
	t.Helper()
	var x, y any
	if json.Unmarshal(a, &x) != nil || json.Unmarshal(b, &y) != nil {
		return false
	}
	return reflect.DeepEqual(x, y)
}

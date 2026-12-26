package apidreplay

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// The updates unit's recorded parity case (U1, SCA-9167): the real GitHub client against a stub
// that serves the case's rows, the real release-list store on Redis, and the unit's route.

// recordedCase is the part of a parity-case/v1 file (recorded from Python by
// parity/port_goldens) this replay reads.
type updatesCase struct {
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
		Effects    []json.RawMessage  `json:"effects"` // the calls Python made to GitHub
	} `json:"then"`
}

// U1 (SCA-9167): GitHub's page 2 fails, nothing is cached and no last-known-good list exists.
// Python serves what page 1 held and caches it for a minute without recording it as last good;
// Go must answer the same and leave the same keys.
func TestUpdatesAFailedRefreshWithNoLastGoodListReplaysPythonsRecordedAnswer(t *testing.T) {
	replayUpdates(t, "updates-releases-failed-refresh-no-lkg-serves-what-it-read")
}

// SCA-10339: a backport published after a higher version is not the newest firmware.
func TestUpdatesAHigherFirmwareVersionBeatsALaterBackportAsPythonRecorded(t *testing.T) {
	for _, route := range []string{"latest", "stable"} {
		t.Run(route, func(t *testing.T) {
			replayUpdates(t, "updates-releases-"+route+"-higher-version-beats-later-backport")
		})
	}
}

func replayUpdates(t *testing.T, id string) {
	t.Helper()
	data, err := os.ReadFile("../../internal/api/updates/testdata/parity/" + id + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var c updatesCase
	if err = json.Unmarshal(data, &c); err != nil {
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
				if _, werr := w.Write(row.Respond.JSON); werr != nil {
					t.Error(werr)
				}
				return
			}
		}
		w.WriteHeader(599)
	}))
	t.Cleanup(server.Close)

	redis := redistest.Open(t, os.Getenv)
	namespace := redistest.Unique(t, "updatesreplay-") + ":"
	github, err := githubreleases.New(githubreleases.Config{Base: server.URL}, safehttp.NewBreakers(clock.System{}), clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(github.Close)
	at := clock.Fixed{T: time.Date(2026, 3, 1, 10, 0, 0, 0, time.UTC)} // the case's given.clock
	lists, err := updatesstore.NewReleaseLists(redis, github, at, namespace, nil)
	if err != nil {
		t.Fatal(err)
	}
	unit, err := updates.Unit(updates.Ports{
		Registry: noUpdates{}, Releases: lists, Pointers: noUpdates{}, Previews: noUpdates{}, Policies: noUpdates{},
		Notices: noUpdatesNotice{}, Clock: at, Mode: updates.PointersLegacy,
	})
	if err != nil {
		t.Fatal(err)
	}
	cacheKey := func(path string) string {
		return "cache:" + base64.StdEncoding.EncodeToString([]byte(namespace+path))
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
	body, err := json.Marshal(out.Body)
	if err != nil {
		t.Fatal(err)
	}
	if status != c.Then.Status || !sameUpdatesJSON(t, body, c.Then.Body) {
		t.Errorf("Go answered %d %s; Python %d %s", status, body, c.Then.Status, c.Then.Body)
	}
	if asked != len(c.Then.Effects) {
		t.Errorf("GitHub asked %d times, Python asked %d times", asked, len(c.Then.Effects))
	}
	for _, key := range c.Given.RedisObserve {
		path, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(key, "cache:"))
		if err != nil {
			t.Fatal(err)
		}
		got, ok, err := redis.Get(context.Background(), cacheKey(string(path)))
		if err != nil {
			t.Fatal(err)
		}
		want := c.Then.RedisAfter[key]
		switch {
		case want == nil && ok:
			t.Errorf("%s: Go wrote %.120s; Python left it absent", path, got)
		case want != nil && (!ok || !sameUpdatesJSON(t, []byte(got), []byte(*want))):
			t.Errorf("%s: Go holds %.120s; Python holds %.120s", path, got, *want)
		case want != nil:
			ttl, err := redis.Do(context.Background(), "TTL", cacheKey(string(path)))
			if err != nil || ttl.Int <= 0 || ttl.Int > 60 {
				t.Errorf("%s: TTL %+v (%v); Python writes 60 s", path, ttl, err)
			}
		}
	}
}

func sameUpdatesJSON(t *testing.T, a, b []byte) bool {
	t.Helper()
	var x, y any
	if json.Unmarshal(a, &x) != nil || json.Unmarshal(b, &y) != nil {
		return false
	}
	// encoding/json sorts map keys, so equal values marshal to equal bytes.
	cx, errX := json.Marshal(x)
	cy, errY := json.Marshal(y)
	return errX == nil && errY == nil && bytes.Equal(cx, cy)
}

// noUpdates stands in for every updates port the firmware route does not read.
type noUpdates struct{}

func (noUpdates) Release(context.Context, apix.Call, string) (rules.Manifest, bool, error) {
	return rules.Manifest{}, false, nil
}

func (noUpdates) Resolve(context.Context, apix.Call, rules.Channel) updates.PointerLookup {
	return updates.PointerLookup{}
}

func (noUpdates) Current(context.Context, apix.Call, string) (rules.PreviewManifest, bool, error) {
	return rules.PreviewManifest{}, false, nil
}

func (noUpdates) Immutable(context.Context, apix.Call, string, string) (rules.PreviewManifest, bool, error) {
	return rules.PreviewManifest{}, false, nil
}

func (noUpdates) Document(context.Context, apix.Call) (map[string]any, bool, error) {
	return nil, false, nil
}

type noUpdatesNotice struct{}

func (noUpdatesNotice) Current(context.Context, apix.Call) *rules.Notice { return nil }

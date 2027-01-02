package apidreplay

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type stableVectors struct {
	Currents  map[string]json.RawMessage `json:"currents"`
	Manifests map[string]json.RawMessage `json:"manifests"`
	Paths     []string                   `json:"paths"`
	Requests  []json.RawMessage          `json:"requests"`
	Results   []struct {
		outcome
		Deleted []string `json:"deleted"`
	} `json:"results"`
	Groups []stableGroup `json:"groups"`
}
type stableGroup struct {
	Down    bool     `json:"down"`
	Auth    string   `json:"auth"`
	Current string   `json:"current"`
	Target  string   `json:"target"`
	Pairs   [][2]int `json:"pairs"`
}

func (v stableVectors) expand(t *testing.T, row stableGroup, pair [2]int) []byte {
	t.Helper()
	result := v.Results[pair[1]]
	c := parityCase{ID: "desktop-control-stable", Then: &result.outcome}
	c.Given.RedisDown = row.Down
	c.Given.Clock = time.Date(2026, 12, 26, 3, 4, 5, 125000000, time.UTC)
	c.Given.Variables = map[string]string{"namespace": caseUID}
	c.Given.Firestore = map[string]json.RawMessage{}
	if d := v.Currents[row.Current]; d != nil {
		c.Given.Firestore["desktop_update_channels/macos-stable"] = d
	}
	if d := v.Manifests[row.Target]; d != nil {
		var doc struct {
			Fields map[string]struct {
				Value string `json:"stringValue"`
			} `json:"fields"`
		}
		if err := json.Unmarshal(d, &doc); err != nil {
			t.Fatal(err)
		}
		c.Given.Firestore["desktop_release_manifests/"+doc.Fields["release_id"].Value] = d
	}
	key := func(path string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(caseUID+path)) }
	c.Given.Redis = map[string]string{}
	for _, path := range v.Paths {
		c.Given.Redis[key(path)] = "cached"
	}
	c.Then.RedisChanged = map[string]any{}
	for _, path := range result.Deleted {
		c.Then.RedisChanged[key(path)] = nil
	}
	c.When.Method = "POST"
	c.When.Path = "/v2/desktop/channels/promote"
	c.When.Headers = [][2]string{{"Content-Type", "application/json"}}
	headers := map[string][2]string{"ok": {"Secret-Key", apitest.TestAdminKey}, "bad": {"Secret-Key", "bad"}, "alternate": {"X-Admin-Key", apitest.TestAdminKey}}
	if row.Auth != "missing" {
		c.When.Headers = append(c.When.Headers, headers[row.Auth])
	}
	c.When.JSON = v.Requests[pair[0]]
	raw, err := json.Marshal(c)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func TestDesktopStable(t *testing.T) {
	t.Parallel()
	host := docstoretest.Host()
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	var v stableVectors
	readPublisherCases(t, "stable", &v)
	mount := operatorMount(nil)
	i := 0
	for _, row := range v.Groups {
		for _, pair := range row.Pairs {
			t.Run(fmt.Sprintf("%d-%s-%s", i, row.Current, row.Target), func(t *testing.T) {
				t.Parallel()
				replayOne(t, host, leaseRedis(t), v.expand(t, row, pair), "/v2/desktop/channels/promote", "desktop-control-stable", mount, nil)
			})
			i++
		}
	}
	if i != 535 {
		t.Fatalf("stable vectors %d", i)
	}
}

func operatorMount(source *githubreleases.Candidates) build {
	return func(t *testing.T, e env) apix.Unit {
		t.Helper()
		cache, err := updatesstore.NewPointerCache(e.Redis, e.Clock, e.Variables["namespace"], nil)
		if err != nil {
			t.Fatal(err)
		}
		return updates.WithOperators(publisherMount(source)(t, e), updatesstore.NewDocuments(e.Docs), updatesstore.NewPublisher(e.Docs, cache), source, e.Clock)
	}
}
func TestDesktopOperatorValidation(t *testing.T) {
	t.Parallel()
	replayDesktopValidation(t, "operator_validation", 98, operatorMount(nil))
}

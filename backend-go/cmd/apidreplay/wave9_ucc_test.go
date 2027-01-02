package apidreplay

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestWave9UCC(t *testing.T) {
	t.Parallel()
	t.Run("desktop", wave9Desktop)
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"users", usersReplayUnit},
		{"content", func(_ *testing.T, e env) apix.Unit {
			s := usercontentstore.New(e.Docs, e.Redis, e.Clock, func() string { return mutationID(e) })
			u := usercontent.Unit(s.Ports(), e.Clock)
			hooks := usercontentstore.NewSliceB(s, usercontentstore.SliceBConfig{})
			web := usercontent.SliceBUnit(hooks, hooks)
			u.Routes = append(u.Routes, web.Routes...)
			u.Reasons = append(u.Reasons, "account_gate_busy", "invalid_webhook_url")
			return u
		}},
		{"chat", func(_ *testing.T, e env) apix.Unit {
			codec := crypt.New(corpusKey)
			s := chatsessionstore.New(e.Docs, e.Clock, func() string { return mutationID(e) }, &codec)
			return chatsessions.Unit(s, s)
		}},
		{"conversations", func(_ *testing.T, e env) apix.Unit {
			views := conversationviews.New(e.Docs, crypt.New(corpusKey)).
				WithList(conversationviews.ListConfig{
					ReadBudget: 24 * time.Second, MaxDocuments: 25_000, LeanSkip: true,
					Redis: homemode.RedisExists(e.Redis), Caches: homemode.NewCaches(), Zones: rowfacts.NewZoneCache(1),
					Env: func(key string) (string, bool) { value, ok := e.Variables[key]; return value, ok },
				}, e.Clock, nil).
				WithMedia(e.Redis, wave9Recordings(e.Objects))
			return conversations.Unit(views, e.Clock)
		}},
		{"auth", wave9Auth},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/wave9-ucc-"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}

// These rejection paths must finish before any provider or Firebase call.
type unexpectedAuthCall struct{ t *testing.T }

func (a unexpectedAuthCall) Exchange(context.Context, apix.Call, rules.Provider, string) (authsession.Credentials, error) {
	a.t.Error("unexpected provider exchange")
	return authsession.Credentials{}, authsession.ErrIncomplete
}

func (a unexpectedAuthCall) SignIn(context.Context, apix.Call, authsession.Credentials) (authsession.Account, error) {
	a.t.Error("unexpected Firebase sign-in")
	return authsession.Account{}, authsession.ErrIncomplete
}

func (a unexpectedAuthCall) SetDisplayName(context.Context, apix.Call, string, string) error {
	a.t.Error("unexpected profile change")
	return authsession.ErrIncomplete
}

func (a unexpectedAuthCall) Mint(context.Context, apix.Call, string) (string, error) {
	a.t.Error("unexpected token mint")
	return "", authsession.ErrIncomplete
}

func wave9Auth(t *testing.T, e env) apix.Unit {
	t.Helper()
	schemes := rules.DefaultSchemes()
	store, err := authsessionstore.New(e.Redis, schemes)
	if err != nil {
		t.Fatal(err)
	}
	off := unexpectedAuthCall{t}
	return authsession.Unit(authsession.Ports{
		Store: store, Providers: off, Identity: off, Minter: off,
		Referrals: authsession.NoReferrals{}, IDs: authsessionstore.IDs{}, Clock: e.Clock, Schemes: schemes,
	})
}

// Desktop pointers are global. Use the same per-replay namespace as the stable
// and beta vectors for both seeded keys and recorded changes.
func wave9Desktop(t *testing.T) {
	t.Parallel()
	host := desktopStores(t)
	files, err := filepath.Glob("testdata/wave9-ucc-desktop/*-*.json")
	if err != nil || len(files) == 0 {
		t.Fatalf("desktop fixtures: %v (%v)", files, err)
	}
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c parityCase
		if err := json.Unmarshal(raw, &c); err != nil || c.Then == nil {
			t.Fatalf("%s: invalid recording: %v", file, err)
		}
		t.Run(c.ID, func(t *testing.T) {
			t.Parallel()
			c.Given.Variables = map[string]string{"namespace": caseUID}
			c.Given.Redis = wave9CacheKeys(t, c.Given.Redis)
			c.Then.RedisChanged = wave9CacheKeys(t, c.Then.RedisChanged)
			if c.When.Path == "/v2/desktop/beta/breakglass" {
				betaCacheJSON(t, c.Then.RedisChanged)
			}
			replayOne(t, host, leaseRedis(t), []byte(compact(t, c)), c.When.Path, c.ID, operatorMount(nil), nil)
		})
	}
}

func wave9CacheKeys[V any](t *testing.T, entries map[string]V) map[string]V {
	t.Helper()
	out := make(map[string]V, len(entries))
	for key, value := range entries {
		path, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(key, "cache:"))
		if err != nil || !strings.HasPrefix(key, "cache:") {
			t.Fatalf("invalid desktop cache key %q", key)
		}
		out["cache:"+base64.StdEncoding.EncodeToString([]byte(caseUID+string(path)))] = value
	}
	return out
}

// The Python storage fake seeds bucket/object keys from given.objects.
type wave9Recordings map[string]any

func (objects wave9Recordings) Exists(_ context.Context, owner, id string) (bool, error) {
	_, ok := objects["recordings-test/"+owner+"/"+id+".wav"]
	return ok, nil
}

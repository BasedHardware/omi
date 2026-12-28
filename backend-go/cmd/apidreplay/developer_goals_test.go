package apidreplay

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestDeveloperGoals(t *testing.T) {
	auth := make(apix.Authenticators)
	replay(t, unpackCases(t, "developer-goals"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		verify, err := devapistore.NewAuthenticator(e.Docs, devapistore.NewCache(e.Redis), e.Clock, e.Docs.TouchDeveloperCredential)
		if err != nil {
			t.Fatal(err)
		}
		auth[apix.AuthDevAPIKey] = verify
		allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
		fences := developer.Fences{Cutover: allow, Directory: allow, DailyCap: allow}
		limits := func(ctx context.Context, _ apix.Call, l apix.RateLimit, key string) (apix.Count, error) {
			return redisLimiter{e.Redis}.Take(ctx, l, key)
		}
		ids := func() string {
			sum := sha256.Sum256([]byte(fmt.Sprintf("parity-id:%d:4", e.IDSeed)))
			id := uuid.UUID(sum[:16])
			id[6] = id[6]&15 | 64
			id[8] = id[8]&63 | 128
			return id.String()
		}
		cache := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{}).Invalidator()
		return developer.Goals(goalstore.New(e.Docs, e.Clock, ids, cache), limits, fences)
	}, func(d *apitest.Deps) { d.Auth = auth })
}

// Goal updates rotate the writer ticket with a new random 16-byte value.
func maskGoalVersion(t *testing.T, state any, uid string) {
	t.Helper()
	keys, ok := state.(map[string]any)
	if !ok {
		return
	}
	entry, ok := keys[actionitemstore.TicketKey(uid)].(map[string]any)
	if !ok {
		return
	}
	value, ok := entry["value"].(string)
	if !ok {
		t.Fatal("missing task version")
	}
	if raw, err := hex.DecodeString(value); err != nil || len(raw) != 16 {
		t.Fatal("invalid task version")
	}
	entry["value"] = "<version>"
}

// The credential cache is keyed by a token digest, not by the replay owner.
func goalCredential(t *testing.T, rdb *redisx.Client, c parityCase) string {
	t.Helper()
	key := ""
	for k := range c.Given.Redis {
		if strings.HasPrefix(k, "dev_api_key:") {
			key = k
			break
		}
	}
	for _, h := range c.When.Headers {
		if token, ok := strings.CutPrefix(h[1], "Bearer "); ok && strings.HasPrefix(token, "omi_dev_") {
			key = "dev_api_key:" + hashHex(strings.TrimPrefix(token, "omi_dev_"))
		}
	}
	if key != "" {
		t.Cleanup(func() {
			if _, err := rdb.Do(context.WithoutCancel(t.Context()), "DEL", key); err != nil {
				t.Error(err)
			}
		})

	}
	return key
}

// Compare JSON cache contents independently of serializer whitespace.
func goalCacheJSON(t *testing.T, state map[string]any, key string) {
	t.Helper()
	if entry, ok := state[key].(map[string]any); ok {
		text, valid := entry["value"].(string)
		if !valid {
			t.Fatal("credential cache is not a string")
		}
		var value map[string]any
		if err := json.Unmarshal([]byte(text), &value); err != nil {
			t.Fatal(err)
		}
		entry["value"] = value
	}
}

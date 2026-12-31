package apidreplay

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Screen cursors encode the recorded UID. Keep it fixed in a fresh project
// and include the credential cache and revocation marker in the Redis delta.
func TestDeveloperReads(t *testing.T) {
	host, db := desktopStores(t)
	files, err := filepath.Glob("testdata/developer-reads/developer-reads-*.json")
	if err != nil || len(files) == 0 {
		t.Fatalf("missing developer reads: %v", err)
	}
	for _, file := range files {
		t.Run(strings.TrimSuffix(filepath.Base(file), ".json"), func(t *testing.T) {
			raw, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			var c parityCase
			if err := json.Unmarshal(raw, &c); err != nil || c.Then == nil || c.ExpectGo != nil {
				t.Fatalf("expected Python recording: %v", err)
			}
			replayDeveloperRead(t, host, db, c, raw)
		})
	}
}

func replayDeveloperRead(t *testing.T, host string, db *redisx.Client, c parityCase, raw []byte) {
	t.Helper()
	ctx := t.Context()
	project := "demo-dev-" + strings.ToLower(rand.Text()[:10])
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, memoryCosts(t, c, raw)...)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	em := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	em.seed(t, c.Given.Firestore)
	credential := goalCredential(t, db, c)
	var keys []string
	if credential != "" {
		keys = reserveAppKeys(t, db, []string{credential, "api_key:revoked:dev:" + strings.TrimPrefix(credential, "dev_api_key:")})
	}
	seedReplayRedis(t, db, caseUID, project, c)
	fixed := clock.Fixed{T: c.Given.Clock}
	verify, err := devapistore.NewAuthenticator(docs, devapistore.NewCache(db), fixed, docs.TouchDeveloperCredential)
	if err != nil {
		t.Fatal(err)
	}
	allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
	fences := developer.Fences{Cutover: allow, Directory: allow, DailyCap: allow}
	limits := func(ctx context.Context, _ apix.Call, l apix.RateLimit, key string) (apix.Count, error) {
		return redisLimiter{db}.Take(ctx, l, key)
	}
	unit := developer.Reads(devapistore.New(docs, fixed, 0), limits, fences)
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = verify
	kit := apitest.Open(t, unit, apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{db}, Clock: fixed, Auth: auth})
	before, redisBefore := em.dump(t), ownerKeys(ctx, t, db, caseUID, keys...)
	got := httptest.NewRecorder()
	started := clock.System{}.Now()
	kit.Handler().ServeHTTP(got, request(t, c))
	in := window{started.Add(-2 * time.Second), clock.System{}.Now().Add(2 * time.Second)}
	checkMemoryWire(t, c.ID, raw, got, c.Then, in)
	checkProductContent(t, c.ID, got.Body.String())
	checkReplayResponse(t, got, c.Then, in, c.ID)
	diffKeyed(t, "document", in.mask(changed(t, before, em.dump(t))), normal(t, c.Then.FirestoreAfter), func(_ *testing.T, a, b any) bool { return sameStored(a, b) })
	writes := redisChanges(t, redisBefore, ownerKeys(ctx, t, db, caseUID, keys...))
	goalCacheJSON(t, writes, credential)
	goalCacheJSON(t, c.Then.RedisChanged, credential)
	diffKeyed(t, "redis key", normal(t, writes), normal(t, c.Then.RedisChanged), sameRedisEntry)
}

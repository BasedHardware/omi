package appsstore_test

import (
	"encoding/json"
	"errors"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The tests in this file use the shared catalog cache keys, so none calls t.Parallel.

func TestPublicLoadsTheApprovedPublicSetOnceAndWritesPythonsCache(t *testing.T) {
	b := openSerial(t)
	listed := b.app("listed", func(f map[string]any) {
		f["created_at"] = time.Date(2026, 12, 1, 10, 0, 0, 500000000, time.UTC)
		f["chat_prompt"], f["client_secret"] = "be helpful", "s3cret"
		f["external_integration"] = map[string]any{"webhook_url": "https://hook.example.test", "mcp_oauth_tokens": map[string]any{"access_token": "tok"}}
	})
	b.app("private", func(f map[string]any) { f["private"] = true })
	b.app("pending", func(f map[string]any) { f["approved"] = false })
	b.app("malformed", func(f map[string]any) { delete(f, "name") })
	b.do("SET", "plugins:"+listed+":installs", "17")

	var snapshot appscatalog.Snapshot
	var err error
	cold := b.counted(func() { snapshot, err = b.store.Public(t.Context(), b.call(""), false) })
	if err != nil || !slices.Equal(appIDs(snapshot.Apps), []string{listed}) || snapshot.Installs[listed] != 17 || snapshot.Ratings != nil {
		t.Fatalf("snapshot = %v, %+v, %v", appIDs(snapshot.Apps), snapshot.Installs, err)
	}
	if cold != 2 {
		t.Fatalf("a cold load reads the matching documents once (listed and malformed), read %d", cold)
	}
	cached := b.do("GET", publicKey).Str
	var records []map[string]any
	if err = json.Unmarshal([]byte(cached), &records); err != nil || len(records) != 2 {
		t.Fatalf("the shared cache holds the reduced documents: %s, %v", cached, err)
	}
	for _, leaked := range []string{"s3cret", "client_secret", "tok", "mcp_oauth_tokens", "chat_prompt", "be helpful"} {
		if strings.Contains(cached, leaked) {
			t.Fatalf("the shared cache carries %q: %s", leaked, cached)
		}
	}
	if !strings.Contains(cached, `"created_at":"2026-12-01 10:00:00.500000+00:00"`) || !strings.Contains(cached, `"webhook_url":"https://hook.example.test"`) {
		t.Fatalf("the cache is in Python's form: %s", cached)
	}
	if ttl := b.do("TTL", publicKey).Int; ttl <= 0 || ttl > 600 {
		t.Fatalf("the cache expires within ten minutes, ttl = %d", ttl)
	}

	b.clock.advance(12 * time.Second)
	warm := b.counted(func() { snapshot, err = b.store.Public(t.Context(), b.call(""), false) })
	if err != nil || warm != 0 || snapshot.Age != 12*time.Second {
		t.Fatalf("a fresh snapshot reads nothing and reports its age: %d reads, age %v, %v", warm, snapshot.Age, err)
	}
}

func TestPublicServesFirestoreAfterOneRejectedCacheWrite(t *testing.T) {
	b := openSerial(t)
	listed := b.app("listed", nil)

	cfg := redistest.Config(t, os.Getenv)
	cfg.Username, cfg.Password = b.id("catalog-reader"), b.id("password")
	b.do("ACL", "SETUSER", cfg.Username, "on", ">"+cfg.Password, "+get", "+mget",
		"~"+publicKey, "~plugins:"+listed+":installs")
	t.Cleanup(func() { b.do("ACL", "DELUSER", cfg.Username) })

	client, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})

	store := appsstore.New(b.docs, client, b.clock)
	snapshot, err := store.Public(t.Context(), b.call(""), false)
	if err != nil || !slices.Equal(appIDs(snapshot.Apps), []string{listed}) {
		t.Fatalf("Firestore catalog after rejected cache write = %v, %v", appIDs(snapshot.Apps), err)
	}
	if failures := store.CacheWriteFailures(); failures != 1 {
		t.Fatalf("rejected cache writes = %d, want 1", failures)
	}
}

func TestARemovedAppIsServedForAtMostTheSnapshotAndCacheLifetimes(t *testing.T) {
	b := openSerial(t)
	gone := b.app("gone", nil)
	if snapshot, err := b.store.Public(t.Context(), b.call(""), false); err != nil || len(snapshot.Apps) != 1 {
		t.Fatalf("first load: %v", err)
	}
	b.remove("plugins_data", gone)

	b.clock.advance(appsstore.SnapshotTTL - time.Second)
	if snapshot, err := b.store.Public(t.Context(), b.call(""), false); err != nil || len(snapshot.Apps) != 1 {
		t.Fatalf("inside the snapshot lifetime the removed app is still listed: %v", err)
	}
	b.clock.advance(2 * time.Second)
	reloaded := b.counted(func() {
		if snapshot, err := b.store.Public(t.Context(), b.call(""), false); err != nil || len(snapshot.Apps) != 1 || snapshot.Age != 0 {
			t.Fatalf("after it, the snapshot reloads from the shared cache, which still lists it: %v", err)
		}
	})
	if reloaded != 0 {
		t.Fatalf("a reload from the shared cache reads no Firestore document, read %d", reloaded)
	}
	// Python's writer deletes the key when the public set changes.
	b.do("DEL", publicKey)
	if snapshot, err := b.store.Public(t.Context(), b.call(""), false); err != nil || len(snapshot.Apps) != 1 {
		t.Fatalf("an invalidation is not seen before the snapshot expires: %v", err)
	}
	b.clock.advance(appsstore.SnapshotTTL)
	if snapshot, err := b.store.Public(t.Context(), b.call(""), false); err != nil || len(snapshot.Apps) != 0 {
		t.Fatalf("one snapshot lifetime after the invalidation the app is gone: %v, %v", appIDs(snapshot.Apps), err)
	}
}

func TestPublicReadsACachePythonWroteAndDropsItsCredentials(t *testing.T) {
	b := openSerial(t)
	id := b.id("from-python")
	b.do("SET", publicKey, `[{"id":"`+id+`","name":"From Python","category":"other","author":"A","description":"d","image":"i",`+
		`"capabilities":["memories","chat"],"approved":true,"private":false,"created_at":"2026-12-01 10:00:00+00:00",`+
		`"access_token":"tok","external_integration":{"webhook_url":"https://hook.example.test","client_secret":"s3cret"}},`+
		`{"name":"no id"}]`)
	b.do("SET", "plugins:"+id+":reviews", `{"uid-test-b":{"score":5,"review":"x"},"uid-test-a":{"score":"2","review":""}}`)
	var snapshot appscatalog.Snapshot
	var err error
	reads := b.counted(func() { snapshot, err = b.store.Public(t.Context(), b.call(""), true) })
	if err != nil || reads != 0 || len(snapshot.Apps) != 1 {
		t.Fatalf("a cache hit reads no Firestore document: %d reads, %v, %v", reads, appIDs(snapshot.Apps), err)
	}
	app := snapshot.Apps[0]
	if app.CreatedAt.String() != "2026-12-01T10:00:00Z" || !slices.Equal(app.Capabilities, []string{"chat", "memories"}) ||
		*app.Integration.WebhookURL != "https://hook.example.test" {
		t.Fatalf("app = %+v", app)
	}
	rating := snapshot.Ratings[id]
	if rating.Count != 2 || rating.Average == nil || *rating.Average != 3.5 {
		t.Fatalf("rating = %+v", rating)
	}
}

func TestReviewAggregatesAreAddedToAFreshSnapshotWhenFirstAskedFor(t *testing.T) {
	b := openSerial(t)
	id := b.app("rated", nil)
	b.do("SET", "plugins:"+id+":reviews", `{"uid-test-a":{"score":4,"review":"ok"}}`)
	if snapshot, err := b.store.Public(t.Context(), b.call(""), false); err != nil || snapshot.Ratings != nil {
		t.Fatalf("without reviews there are no aggregates: %v", err)
	}
	reads := b.counted(func() {
		snapshot, err := b.store.Public(t.Context(), b.call(""), true)
		if err != nil || snapshot.Ratings[id].Count != 1 {
			t.Fatalf("with reviews: %+v, %v", snapshot.Ratings, err)
		}
	})
	if reads != 0 {
		t.Fatalf("adding aggregates reads Redis only, read %d documents", reads)
	}
}

func TestPopularLoadsApprovedPopularAppsWithThirtyMinuteCache(t *testing.T) {
	b := openSerial(t)
	popular := b.app("popular", func(f map[string]any) { f["is_popular"] = true })
	b.app("plain", nil)
	b.app("popular-pending", func(f map[string]any) { f["is_popular"], f["approved"] = true, false })
	snapshot, err := b.store.Popular(t.Context(), b.call(b.uid("viewer")))
	if err != nil || !slices.Equal(appIDs(snapshot.Apps), []string{popular}) || snapshot.Ratings == nil {
		t.Fatalf("popular = %v, %v", appIDs(snapshot.Apps), err)
	}
	if ttl := b.do("TTL", popularKey).Int; ttl <= 600 || ttl > 1800 {
		t.Fatalf("the popular cache lives thirty minutes, ttl = %d", ttl)
	}
}

func TestAnUnreachableCacheRefusesBeforeFirestoreIsRead(t *testing.T) {
	b := openSerial(t)
	b.app("listed", nil)
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 200 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := down.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	store := appsstore.New(b.docs, down, b.clock)
	reads := b.counted(func() {
		_, err = store.Public(t.Context(), b.call(""), false)
	})
	if !errors.Is(err, appscatalog.ErrCacheUnavailable) || reads != 0 {
		t.Fatalf("err = %v after %d Firestore reads", err, reads)
	}
	if _, err = store.Enabled(t.Context(), b.call(b.uid("viewer"))); !errors.Is(err, appscatalog.ErrSignalsUnavailable) {
		t.Fatalf("a per-user Redis read that fails is a counters refusal: %v", err)
	}
}

func TestAnEndedCallReadsNothing(t *testing.T) {
	b := openSerial(t)
	b.app("listed", nil)
	if _, err := b.store.Public(t.Context(), b.call(""), false); err != nil {
		t.Fatal(err)
	}
	ended := docstoreEnded{}
	if _, err := b.store.Public(t.Context(), ended, false); !errors.Is(err, errEnded) {
		t.Fatalf("an ended call reads nothing: %v", err)
	}
}

func TestRoutesServeTheCatalogOverTheRealStores(t *testing.T) {
	b := openSerial(t)
	chat := b.app("chat", nil)
	mine := b.app("mine", func(f map[string]any) { f["uid"], f["private"], f["approved"] = b.uid("viewer"), true, false })
	b.app("theirs", func(f map[string]any) { f["uid"], f["private"], f["approved"] = b.uid("stranger"), true, false })
	leaving := b.app("leaving", func(f map[string]any) { f["uid"] = b.uid("leaving") })
	b.put(docstore.MarkerCollection, b.uid("leaving"), map[string]any{"wipe_status": "wipe_in_progress"})
	b.do("SADD", "users:"+b.uid("viewer")+":enabled_plugins", chat)
	t.Cleanup(func() { b.do("DEL", "users:"+b.uid("viewer")+":enabled_plugins") })

	body, err := b.handle("/v2/apps", "", nil, map[string]string{"capability": "chat"})
	if err != nil || !strings.Contains(body, `"id":"`+chat+`"`) || strings.Contains(body, mine) || strings.Contains(body, leaving) ||
		!strings.Contains(body, `"pagination":{"total":1,"count":1`) {
		t.Fatalf("/v2/apps = %s, %v", body, err)
	}
	body, err = b.handle("/v1/apps", b.uid("viewer"), nil, map[string]string{"include_reviews": "false"})
	if err != nil || !strings.HasPrefix(body, `[{"id":"`+mine+`"`) || !strings.Contains(body, `"id":"`+chat+`"`) ||
		strings.Contains(body, b.id("theirs")) || strings.Count(body, `"enabled":true`) != 1 {
		t.Fatalf("/v1/apps = %s, %v", body, err)
	}
	body, err = b.handle("/v2/apps/search", b.uid("viewer"), nil, map[string]string{"q": "app chat"})
	if err != nil || !strings.Contains(body, `"data":[{"id":"`+chat+`"`) || !strings.Contains(body, `"total":1`) {
		t.Fatalf("search = %s, %v", body, err)
	}
	body, err = b.handle("/v1/apps/{app_id}", b.uid("viewer"), map[string]string{"app_id": mine}, nil)
	if err != nil || !strings.Contains(body, `"id":"`+mine+`"`) || !strings.Contains(body, `"money_made":null`) {
		t.Fatalf("the owner's detail = %s, %v", body, err)
	}
	if _, err = b.handle("/v1/apps/{app_id}", b.uid("viewer"), map[string]string{"app_id": b.id("theirs")}, nil); err == nil {
		t.Fatal("another user's private app is not found")
	}
	if _, err = b.handle("/v1/apps/{app_id}", b.uid("viewer"), map[string]string{"app_id": leaving}, nil); err == nil {
		t.Fatal("an app whose creator is being deleted is not found")
	}
}

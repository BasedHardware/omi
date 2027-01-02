package apidreplay

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func replayOwner(t *testing.T, route, id string, raw []byte) (string, []byte, bool) {
	t.Helper()
	uid := redistest.Unique(t, caseUID+"-")
	// Chat IDs, signed continuations, sealed transcripts and the synthetic Firebase identity bind the recorded owner.
	firebaseRead := strings.HasPrefix(route, "/v1/conversations/") && (strings.HasSuffix(route, "/analytics") || strings.HasSuffix(route, "/share-recipients"))
	if strings.HasPrefix(id, "app-notification-") || strings.HasPrefix(id, "chat-data-") || firebaseRead || route == "/v2/chat/completions" || route == "/v2/realtime/usage" ||
		strings.HasPrefix(route, "/v1/entities/") && strings.HasSuffix(route, "/page") || route == "/v2/sync-capture-manifest" || route == "/v1/conversations/c/shared" || route == "/v1/folders/fixture/conversations" || route == "/v3/memories" || route == "/v3/memories/ledger-history" ||
		id == "owner-people-people-encrypted-assignment" || strings.HasPrefix(id, "speakers-settings-") ||
		strings.HasPrefix(id, "speakers-matches-") || strings.HasPrefix(id, "speakers-picker-") || strings.Contains(id, "-job-sealed-") {
		uid = caseUID
	}
	// Goal receipts and workstream document IDs hash the original owner.
	if strings.HasPrefix(id, "mutation-goal-") || strings.HasPrefix(id, "wave9-awi-workstreams-") {
		uid = caseUID
	}
	// Task receipt IDs are derived from the exact synthetic owner.
	if taskCase(id) {
		uid = "uid-test-tasks"
	}
	// Storage object names and checksums are bound to the recorded owner.
	if route == "/v2/capture-receipts" || route == "/v2/capture-receipts/upload" {
		uid = "uid-test-receipt"
	}
	if strings.HasPrefix(route, "/v1/sync/audio/") {
		uid = "uid-test-playback"
	}
	raw = renameOwner(raw, uid)
	if strings.HasPrefix(route, "/v1/conversations/") && strings.HasSuffix(route, "/title") {
		job := func(id string) string { return hashHex("search-index\x00" + id + "\x00note-" + id)[:40] }
		raw = bytes.ReplaceAll(raw, []byte(job(caseUID)), []byte(job(uid)))
	}
	return uid, raw, firebaseRead
}

func replayRedis(t *testing.T, rdb *redisx.Client, c parityCase) *redisx.Client {
	t.Helper()
	var err error
	// Python's Redis is down for the request: every component the request reaches gets a
	// client for a closed port. Seeding and reading the test Redis still use rdb.
	served := rdb
	if c.Given.RedisDown {
		if served, err = redisx.New(redisx.Config{Addr: "127.0.0.1:1"}); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if closeErr := served.Close(); closeErr != nil {
				t.Log(closeErr)
			}
		})
	}
	return served
}

func seedReplayRedis(t *testing.T, rdb *redisx.Client, uid, project string, c parityCase) {
	t.Helper()
	ctx := t.Context()
	t.Cleanup(func() { deleteOwnerKeys(t, rdb, uid) })
	if strings.HasPrefix(c.ID, "chat-data-save-") {
		reserveChatMarker(t, rdb, c)
	}
	for key, value := range c.Given.Redis {
		if _, setErr := rdb.Do(ctx, "SET", strings.ReplaceAll(key, projectMark, project), value); setErr != nil {
			t.Fatal(setErr)
		}
	}
	for key, seconds := range c.Given.RedisTTL {
		if _, err := rdb.Do(ctx, "EXPIRE", strings.ReplaceAll(key, projectMark, project), strconv.Itoa(seconds)); err != nil {
			t.Fatal(err)
		}
	}
	if strings.HasPrefix(c.ID, "convwrite-") {
		writers := `fsr:s4:v2:["usage_month_cache","` + uid + `"]:writers`
		for _, token := range c.Given.RedisSets[writers] {
			if _, setErr := rdb.Do(ctx, "SADD", writers, token); setErr != nil {
				t.Fatal(setErr)
			}
		}
	}
	// Fair-use scores are strings. seedSpeech seeds and checks those counters.
	if len(c.Given.RedisZSets) == 0 || strings.HasPrefix(c.ID, "fair-use-") {
		return
	}
	var sets map[string]map[string]int
	if err := json.Unmarshal(c.Given.RedisZSets, &sets); err != nil {
		t.Fatal(err)
	}
	for key, set := range sets {
		for member, score := range set {
			if _, setErr := rdb.Do(ctx, "ZADD", key, strconv.Itoa(score), member); setErr != nil {
				t.Fatal(setErr)
			}
		}
	}
}

func configureProviders(t *testing.T, e env, c parityCase, uid string, raw []byte) {
	t.Helper()
	if strings.HasPrefix(c.ID, "convwrite-") {
		for _, key := range []string{"TYPESENSE_HOST", "FIREBASE_AUTH_EMULATOR_HOST"} {
			if e.Variables[key] == "127.0.0.1" {
				e.Variables[key] = providerOrigin(t, uid, raw)
			}
		}
	}
}

func seedPublicMemories(t *testing.T, rdb *redisx.Client, uid string, c parityCase, redisBefore map[string]any) {
	t.Helper()
	ctx := t.Context()
	if strings.HasPrefix(c.ID, "convwrite-") {
		t.Cleanup(func() {
			if _, e := rdb.Do(context.WithoutCancel(ctx), "SREM", "public-memories", "note-"+uid); e != nil {
				t.Error(e)
			}
		})
		for _, id := range c.Given.RedisSets["public-memories"] {
			if id != "note-"+uid {
				t.Fatal("expected a replay-scoped conversation")
			}
			if _, e := rdb.Do(ctx, "SADD", "public-memories", id); e != nil {
				t.Fatal(e)
			}
		}
		publicHint(t, ctx, rdb, uid, redisBefore)
	}
}

func checkReplayResponse(t *testing.T, got *httptest.ResponseRecorder, want *outcome, in window, id string) {
	t.Helper()
	if got.Code != want.Status {
		t.Errorf("status %d, Python %d", got.Code, want.Status)
	}
	for name, value := range want.Headers {
		if g := got.Header().Get(name); g != value {
			t.Errorf("header %s: %q, Python %q", name, g, value)
		}
	}
	if body := normal(t, in.mask(responseBody(got, id))); !same(t, body, normal(t, want.Body)) {
		t.Errorf("body\n  go:     %s\n  python: %s", compact(t, body), compact(t, want.Body))
	}
}

func seedAppKeys(t *testing.T, rdb *redisx.Client, uid string, c parityCase) []string {
	t.Helper()
	ctx := t.Context()
	var globalKeys []string
	switch {
	case strings.HasPrefix(c.ID, "app-summary-"):
		globalKeys = []string{seedAppSummary(t, rdb, c)}
	case strings.HasPrefix(c.ID, "app-removal-"):
		globalKeys = reserveAppKeys(t, rdb, catalogKeys())
	case strings.HasPrefix(c.ID, "app-notification-") || strings.HasPrefix(c.ID, "app-tasks-"):
		globalKeys = reserveAppKeys(t, rdb, []string{"apps:projection:v2:consumer"})
	case strings.HasPrefix(c.ID, "app-reauthorize-"):
		globalKeys = reserveAppKeys(t, rdb, []string{"mcp_oauth_state:AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"})
	}
	for key, members := range c.Given.RedisSets {
		if namesOwner(key, uid) && len(members) > 0 {
			if _, setErr := rdb.Do(ctx, append([]string{"SADD", key}, members...)...); setErr != nil {
				t.Fatal(setErr)
			}
		}
	}
	return globalKeys
}

func mergeIntakeEffects(t *testing.T, route string, raw []byte, changes map[string]any) {
	t.Helper()
	if route == "/v2/capture-receipts/upload" {
		if control := intakeControl(t, raw); control != nil {
			for k, v := range control.Then.RedisChanged {
				if _, exists := changes[k]; exists {
					t.Fatal("duplicate intake effect")
				}
				changes[k] = v
			}
		}
	}
}

func responseBody(got *httptest.ResponseRecorder, id string) any {
	if got.Body.Len() == 0 {
		return nil
	}
	if strings.Contains(got.Header().Get("Content-Type"), "json") {
		var v any
		if json.Unmarshal(got.Body.Bytes(), &v) == nil {
			return v
		}
	}
	if strings.HasPrefix(id, "synchttp-audio-file-") && (got.Code == 200 || got.Code == 206) {
		return map[string]any{"$sha256": fmt.Sprintf("%x", sha256.Sum256(got.Body.Bytes()))}
	}
	return map[string]any{"$text": got.Body.String()}
}

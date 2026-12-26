package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache/deletionmarkercachetest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// devRead is one developer-read route with Python's admission: the scope its dependency
// requires and the rate policies it charges, in order (backend/dependencies.py:447-505,
// routers/developer_read.py:55-63, routers/developer_key.py:28).
type devRead struct {
	path, scope string
	buckets     []string
	maxes       []int
}

var devReads = []devRead{
	{"/v1/dev/key", "", []string{"key_read"}, []int{120}},
	{"/v1/dev/user/action-items", "action_items:read", []string{"action_items_read"}, []int{120}},
	{"/v1/dev/user/daily-summaries", "conversations:read", []string{"conversation_reads_total", "conversations_read"}, []int{60, 60}},
	{"/v1/dev/user/daily-summaries/s1", "conversations:read", []string{"conversation_reads_total", "conversation_detail_read"}, []int{60, 60}},
	{"/v1/dev/user/folders", "conversations:read", []string{"conversation_reads_total", "conversations_read"}, []int{60, 60}},
	{"/v1/dev/user/people", "people:read", []string{"conversations_read"}, []int{60}},
	{"/v1/dev/user/profile", "profile:read", []string{"conversations_read"}, []int{60}},
	{"/v1/dev/user/screen-activity", "screen_activity:read", []string{"conversations_read"}, []int{60}},
}

var allDevScopes = []string{"conversations:read", "memories:read", "action_items:read", "goals:read", "people:read", "profile:read", "screen_activity:read"}

// rateKey is Python's Redis key: rl:{policy}:{prefix}:{uid}:{app_id}:{key_id}
// (utils/other/endpoints.py:843, database/redis_db.py:1356), or the app/key subject for
// /v1/dev/key (with_rate_limit_context, endpoints.py:819-825).
func (c *cardBench) rateKey(path, bucket string) string {
	if path == "/v1/dev/key" {
		return "rl:dev:" + bucket + ":app:developer_api:key:" + c.keyID
	}
	return "rl:dev:" + bucket + ":dev:" + c.owner + ":developer_api:" + c.keyID
}

func openDevReads(t *testing.T) *cardBench {
	t.Helper()
	t.Setenv("APID_LOG_SUCCESS_REQUESTS", "on")
	c, _ := openCards(t, false)
	c.owner = "owner-" + c.keyID // so no line can pass the key id off as the uid
	c.grant(t, allDevScopes)
	c.seedDevReads(t, c.owner, "s1")
	return &c
}

// do sends one GET with this Authorization header exactly, "" for none.
func (c *cardBench) do(t *testing.T, path, authorization string) (*httptest.ResponseRecorder, map[string]int) {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	if authorization != "" {
		req.Header.Set("Authorization", authorization)
	}
	w := httptest.NewRecorder()
	c.tap.start()
	c.handler.ServeHTTP(w, req)
	return w, c.tap.stop()
}

func (c *cardBench) expect(t *testing.T, path string, status int) *httptest.ResponseRecorder {
	t.Helper()
	w, rpc := c.do(t, path, "Bearer "+c.token)
	if w.Code != status {
		t.Fatalf("%s: got %d want %d RPC %v body %.300s", path, w.Code, status, rpc, w.Body.String())
	}
	return w
}

func detail(t *testing.T, w *httptest.ResponseRecorder) any {
	t.Helper()
	var body struct {
		Detail any `json:"detail"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
		t.Fatalf("not JSON: %.200s", w.Body.String())
	}
	return body.Detail
}

func (c *cardBench) noCounters(t *testing.T, route devRead) {
	t.Helper()
	for _, bucket := range route.buckets {
		if !c.redisDo(t, "GET", c.rateKey(route.path, bucket)).Nil {
			t.Errorf("%s: refused request spent %s", route.path, bucket)
		}
	}
}

func hexKey(seed string) string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte(seed)))[:32]
}

// Every refused credential is a 401 with Python's detail (dependencies.py:338-357,
// utils/api_key_families.py:51-78) and spends no quota. Only a well-formed key reaches
// storage. An admin impersonation token and a Firebase ID token are not Developer keys.
func TestDevReadRefusesWrongCredentials(t *testing.T) {
	c := openDevReads(t)
	missing := "Missing or invalid Authorization header. Must be 'Bearer API_KEY'"
	malformed := "Malformed Developer API key. Expected omi_dev_ followed by 32 hexadecimal characters; copy the full secret, not the displayed key prefix."
	cases := []struct {
		name, header, detail string
		storage              bool
	}{
		{"missing", "", missing, false},
		{"not bearer", "Basic " + c.token, missing, false},
		{"raw key", c.token, missing, false},
		{"malformed", "Bearer omi_dev_XYZ", malformed, false},
		{"upper hex", "Bearer omi_dev_" + strings.ToUpper(hexKey("x")), malformed, false},
		{"prefix only", "Bearer omi_dev_aaaa...bbbb", malformed, false},
		{"firebase", "Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1In0.c2ln", malformed, false},
		{"admin", apitest.Bearer(c.owner), malformed, false},
		{"mcp", "Bearer omi_mcp_" + hexKey("m"), "", false},
		{"unknown", "Bearer omi_dev_" + hexKey("unknown"), "Unknown or revoked Developer API key. Check the full secret or create a new key.", true},
	}
	for _, route := range devReads {
		for _, tc := range cases {
			w, rpc := c.do(t, route.path, tc.header)
			got := detail(t, w)
			if w.Code != 401 || (tc.detail != "" && got != tc.detail) || strings.Contains(w.Body.String(), c.owner) {
				t.Errorf("%s %s: %d %v", route.path, tc.name, w.Code, got)
			}
			if tc.name == "mcp" && !strings.HasPrefix(fmt.Sprint(got), "MCP API keys (omi_mcp_...) only authenticate") {
				t.Errorf("%s mcp detail %v", route.path, got)
			}
			if !tc.storage && len(rpc) != 0 {
				t.Errorf("%s %s reached Firestore: %v", route.path, tc.name, rpc)
			}
			c.noCounters(t, route)
		}
	}
}

// A revoke writes the marker before it deletes the document (redis_db.py:1088-1092), and the
// marker is read before and after every cache hit, so a revoked key stops at its next request
// in Go as in Python, cached or not. Deleting the document without the revoke path leaves the
// positive cache: both runtimes then admit the key until the cache entry's hour runs out.
func TestDevReadRevocation(t *testing.T) {
	c := openDevReads(t)
	for _, route := range devReads {
		c.expect(t, route.path, 200)
	}
	c.redisDo(t, "SET", "api_key:revoked:dev:"+c.hash, "1", "EX", "60")
	for _, route := range devReads {
		w := c.expect(t, route.path, 401)
		if detail(t, w) != "Unknown or revoked Developer API key. Check the full secret or create a new key." {
			t.Errorf("%s: %s", route.path, w.Body.String())
		}
	}
	c.redisDo(t, "DEL", "api_key:revoked:dev:"+c.hash)

	// Out-of-band document removal: the cached grant still answers, for at most its TTL.
	if _, err := c.fs.Raw.Doc("dev_api_keys/" + c.keyID).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	c.expect(t, "/v1/dev/user/profile", 200)
	ttl := c.redisDo(t, "TTL", "dev_api_key:"+c.hash)
	if ttl.Int <= 0 || ttl.Int > 3600 {
		t.Fatalf("cached grant TTL %d", ttl.Int)
	}
	c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
	c.expect(t, "/v1/dev/user/profile", 401)
	c.expect(t, "/v1/dev/key", 401)
}

// The owner's revoke through apid's own DELETE /v1/dev/keys/{id} ends a warm key at once.
func TestDevReadRevokedThroughDelete(t *testing.T) {
	c := openDevReads(t)
	for _, route := range devReads {
		c.expect(t, route.path, 200)
	}
	revoke, err := c.batch.developerWrite()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, revoke, apitest.Deps{Gate: c.batch, Limiter: c.batch})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodDelete, "/v1/dev/keys/"+c.keyID, nil)
	req.Header.Set("Authorization", apitest.Bearer(c.owner))
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, req)
	if w.Code != 204 {
		t.Fatalf("revoke %d %s", w.Code, w.Body.String())
	}
	for _, route := range devReads {
		c.expect(t, route.path, 401)
	}
}

// Python's has_scope treats a missing scopes field as the four read-only scopes
// (utils/scopes.py:34-52); an empty list grants nothing. /v1/dev/key needs no scope.
func TestDevReadScopes(t *testing.T) {
	c := openDevReads(t)
	setScopes := func(scopes any) {
		fields := map[string]any{"user_id": c.owner, "hashed_key": c.hash}
		if scopes != nil {
			fields["scopes"] = scopes
		}
		if _, err := c.fs.Raw.Doc("dev_api_keys/"+c.keyID).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
		c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
	}
	legacy := map[string]bool{"": true, "conversations:read": true, "action_items:read": true}
	for _, grant := range []string{"empty", "others", "legacy", "malformed"} {
		for _, route := range devReads {
			switch grant {
			case "empty":
				setScopes([]any{})
			case "others":
				var others []any
				for _, s := range allDevScopes {
					if s != route.scope {
						others = append(others, s)
					}
				}
				setScopes(others)
			case "legacy":
				setScopes(nil)
			case "malformed":
				setScopes(route.scope)
			}
			want := 403
			if route.scope == "" || grant == "legacy" && legacy[route.scope] {
				want = 200
			}
			w := c.expect(t, route.path, want)
			if want == 403 {
				if detail(t, w) != "Insufficient permissions. Required scope: "+route.scope {
					t.Errorf("%s %s: %s", route.path, grant, w.Body.String())
				}
				c.noCounters(t, route)
			}
			if route.path == "/v1/dev/key" && grant == "legacy" {
				var key map[string]any
				if err := json.Unmarshal(w.Body.Bytes(), &key); err != nil || fmt.Sprint(key["scopes"]) != "[conversations:read memories:read action_items:read goals:read]" {
					t.Errorf("legacy key scopes %v", key["scopes"])
				}
			}
			for _, bucket := range route.buckets {
				c.redisDo(t, "DEL", c.rateKey(route.path, bucket))
			}
		}
	}
}

// The deletion gate answers before any content read or quota. A marker the gate's cache has
// not seen yet (a deletion that begins after admission) is caught by the fenced read itself.
func TestDevReadAccountDeletion(t *testing.T) {
	// account_deletion_refusal (database/account_deletion_policy.py:117-124).
	for status, want := range map[string]string{
		"in_progress": "account_deletion_in_progress", "completed": "account_deletion_in_progress",
		"pending_deletion": "account_pending_deletion", "unknown_state": "account_deletion_in_progress",
	} {
		c := openDevReads(t)
		c.expect(t, "/v1/dev/user/profile", 200)
		c.redisDo(t, "DEL", c.rateKey("/v1/dev/user/profile", "conversations_read"))
		deletionmarkercachetest.Mark(t, c.redis, c.fs, c.owner, map[string]any{"wipe_status": status})
		for _, route := range devReads {
			w, rpc := c.do(t, route.path, "Bearer "+c.token)
			code, _ := detail(t, w).(map[string]any)
			if w.Code != 403 || code["code"] != want || code["status"] != status || rpc["RunQuery"] != 0 {
				t.Errorf("%s %s: %d RPC %v %s", status, route.path, w.Code, rpc, w.Body.String())
			}
			c.noCounters(t, route)
		}
	}
	c := openDevReads(t)
	for _, route := range devReads {
		c.expect(t, route.path, 200)
	}
	c.fs.Mark(t, c.owner, map[string]any{"wipe_status": "in_progress"})
	for _, route := range devReads {
		w := c.expect(t, route.path, 503)
		for _, private := range []string{"Profile text", "Window", "Folder", "Alice", "Recap", "Task"} {
			if strings.Contains(w.Body.String(), private) {
				t.Errorf("%s leaked %q after deletion began", route.path, private)
			}
		}
	}
}

// Each route charges Python's policies under Python's Redis keys, so both runtimes count one
// budget during the ramp. A full bucket answers 429 with Python's headers before content is read;
// an unreadable counter answers 503 (endpoints.py:779-816, fail_closed=True).
func TestDevReadLimits(t *testing.T) {
	c := openDevReads(t)
	for _, route := range devReads {
		for _, other := range devReads {
			for _, bucket := range other.buckets {
				c.redisDo(t, "DEL", c.rateKey(other.path, bucket))
			}
		}
		c.expect(t, route.path, 200)
		for _, bucket := range route.buckets {
			key := c.rateKey(route.path, bucket)
			ttl := c.redisDo(t, "TTL", key)
			if c.redisDo(t, "GET", key).Str != "1" || ttl.Int <= 3500 || ttl.Int > 3600 {
				t.Errorf("%s: %s not charged once for an hour (ttl %d)", route.path, key, ttl.Int)
			}
		}
		for i, bucket := range route.buckets {
			key := c.rateKey(route.path, bucket)
			c.redisDo(t, "SET", key, strconv.Itoa(route.maxes[i]), "EX", "900")
			w, rpc := c.do(t, route.path, "Bearer "+c.token)
			retry, _ := strconv.Atoi(w.Header().Get("Retry-After"))
			if w.Code != 429 || w.Header().Get("X-RateLimit-Limit") != strconv.Itoa(route.maxes[i]) ||
				w.Header().Get("X-RateLimit-Remaining") != "0" || retry < 890 || retry > 900 ||
				detail(t, w) != fmt.Sprintf("Rate limit exceeded. Try again in %ds.", retry) || rpc["RunQuery"] != 0 {
				t.Errorf("%s %s: %d %v RPC %v %s", route.path, bucket, w.Code, w.Header(), rpc, w.Body.String())
			}
			for _, later := range route.buckets[i+1:] {
				if c.redisDo(t, "GET", c.rateKey(route.path, later)).Str != "1" {
					t.Errorf("%s: denial by %s spent %s", route.path, bucket, later)
				}
			}
			c.redisDo(t, "SET", key, "broken", "EX", "60")
			w = c.expect(t, route.path, 503)
			if detail(t, w) != "Rate limiter unavailable" {
				t.Errorf("%s broken %s: %s", route.path, bucket, w.Body.String())
			}
			c.redisDo(t, "SET", key, "1", "EX", "3600")
		}
	}
}

// A key's bucket is its own: another key of the same owner and the same key on other routes
// do not share the subject except where Python shares the policy.
func TestDevReadLimitSubjects(t *testing.T) {
	c := openDevReads(t)
	c.expect(t, "/v1/dev/user/profile", 200)
	c.expect(t, "/v1/dev/user/people", 200)
	if got := c.redisDo(t, "GET", c.rateKey("/v1/dev/user/people", "conversations_read")).Str; got != "2" {
		t.Fatalf("people and profile share dev:conversations_read in Python; got %s", got)
	}
	other := hexKey("second-" + c.keyID)
	if _, err := c.fs.Raw.Doc("dev_api_keys/second-"+c.keyID).Set(t.Context(), map[string]any{
		"user_id": c.owner, "scopes": allDevScopes, "hashed_key": fmt.Sprintf("%x", sha256.Sum256([]byte(other))),
		"created_at": time.Now(),
	}); err != nil {
		t.Fatal(err)
	}
	w, _ := c.do(t, "/v1/dev/user/profile", "Bearer omi_dev_"+other)
	if w.Code != 200 || c.redisDo(t, "GET", "rl:dev:conversations_read:dev:"+c.owner+":developer_api:second-"+c.keyID).Str != "1" {
		t.Fatalf("second key %d", w.Code)
	}
}

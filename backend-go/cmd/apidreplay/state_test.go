package apidreplay

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// renameOwner gives the case a fresh owner, so cases never share Redis keys, including the
// forms the owner takes inside a key: its sha256 hex, and base64 in `cache:` keys.
func renameOwner(raw []byte, uid string) []byte {
	pairs := []string{hashHex(caseUID), hashHex(uid), indexJobID(caseUID), indexJobID(uid), hashHex(caseUID + ":inbox-test-key"), hashHex(uid + ":inbox-test-key"),
		hashHex(fmt.Sprintf("[%q]", caseUID)), hashHex(fmt.Sprintf("[%q]", uid))}
	for _, key := range []string{chatKey, ":realtime_hub:turn-1", ":realtime_hub:two"} {
		pairs = append(pairs, hashHex(caseUID+key), hashHex(uid+key))
	}
	if strings.Contains(string(raw), "/dev-harness/chat-first/") {
		pairs = append(pairs, hashHex(caseUID+"-disabled"), hashHex(uid+"-disabled"))
		for _, key := range []string{"cold_start\x1fcold-start:1", "daily_opener\x1fdaily:chat-first-e2e", "deferral_reraise\x1fchat-first-e2e-question-v1"} {
			suffix := "\x1f1\x1f" + key
			pairs = append(pairs, hashHex(caseUID + suffix)[:32], hashHex(uid + suffix)[:32])
		}
	}
	// Synthetic credential hashes name Redis entries independently of the owner.
	if bytes.Contains(raw, []byte("developer-write-")) {
		pairs = append(pairs, hashHex("fixture-dev"), hashHex(uid), hashHex("fixture-mcp"), hashHex(uid))
	}
	if bytes.Contains(raw, []byte("developer-read-")) || bytes.Contains(raw, []byte("developer-goals-")) {
		secret := strings.Repeat("d", 32)
		replacement := hashHex(uid)[:32]
		pairs = append(pairs, hashHex(secret), hashHex(replacement), secret, replacement)
	}
	for _, key := range regexp.MustCompile(`cache:[A-Za-z0-9+/=]+`).FindAll(raw, -1) {
		decoded, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(string(key), "cache:"))
		if err == nil && strings.Contains(string(decoded), caseUID) {
			renamed := strings.ReplaceAll(string(decoded), caseUID, uid)
			pairs = append(pairs, string(key), "cache:"+base64.StdEncoding.EncodeToString([]byte(renamed)))
		}
	}
	return []byte(strings.NewReplacer(append(pairs, caseUID, uid)...).Replace(string(raw)))
}

func hashHex(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

// window masks every instant the real clock produced, as the recorder does: the given clock is
// frozen, so a value inside the run's real time window can only come from the server or the
// wall clock.
type window struct{ low, high time.Time }

var (
	isoTime    = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$`)
	epochNanos = regexp.MustCompile(`(^|\D)(\d{19})(\D|$)`)
)

func (w window) inside(seconds float64) bool {
	return seconds >= float64(w.low.UnixNano())/1e9 && seconds <= float64(w.high.UnixNano())/1e9
}

func (w window) instant(text string) bool {
	at, err := time.Parse(time.RFC3339Nano, text)
	return err == nil && w.inside(float64(at.UnixNano())/1e9)
}

func (w window) mask(v any) any {
	switch x := v.(type) {
	case map[string]any:
		if s, ok := x["timestampValue"].(string); ok && len(x) == 1 {
			if w.instant(s) {
				return map[string]any{"timestampValue": serverTime}
			}
			return x
		}
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = w.mask(e)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = w.mask(e)
		}
		return out
	case string:
		if isoTime.MatchString(x) && w.instant(x) {
			return serverTime
		}
		return epochNanos.ReplaceAllStringFunc(x, func(m string) string {
			digits := strings.TrimFunc(m, func(r rune) bool { return r < '0' || r > '9' })
			n, err := strconv.ParseInt(digits, 10, 64)
			if err != nil || !w.inside(float64(n)/1e9) {
				return m
			}
			return strings.Replace(m, digits, serverTime, 1)
		})
	case float64:
		if w.inside(x) || w.inside(x/1000) {
			return serverTime
		}
	}
	return v
}

// restEmulator seeds and reads documents over the emulator's REST API, in the encoding the
// recorder used, so both runtimes are compared on the same bytes.
type restEmulator struct{ base, documents string }

func (e restEmulator) call(t *testing.T, path string, body any) []byte {
	t.Helper()
	payload, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, e.base+"/v1/"+e.documents+path, bytes.NewReader(payload))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer owner")
	req.Header.Set("Content-Type", "application/json")
	res, err := (&http.Client{Timeout: 30 * time.Second}).Do(req)
	if err != nil {
		t.Fatal(err)
	}
	out, readErr := io.ReadAll(res.Body)
	if closeErr := res.Body.Close(); closeErr != nil {
		t.Error(closeErr)
	}
	if readErr != nil || res.StatusCode != http.StatusOK {
		t.Fatalf("emulator %s: %d %s %v", path, res.StatusCode, out, readErr)
	}
	return out
}

func (e restEmulator) seed(t *testing.T, documents map[string]json.RawMessage) []byte {
	t.Helper()
	if len(documents) == 0 {
		return nil
	}
	writes := make([]any, 0, len(documents))
	for path, raw := range documents {
		var doc struct {
			Fields json.RawMessage `json:"fields"`
		}
		if err := json.Unmarshal(raw, &doc); err != nil {
			t.Fatal(err)
		}
		writes = append(writes, map[string]any{"update": map[string]any{"name": e.documents + "/" + path, "fields": doc.Fields}})
	}
	return e.call(t, ":commit", map[string]any{"writes": writes})
}

// dump is every document, as the recorder's Emulator.dump: path to {"fields": ...}.
func (e restEmulator) dump(t *testing.T) map[string]any {
	t.Helper()
	var rows []struct {
		Document *struct {
			Name   string         `json:"name"`
			Fields map[string]any `json:"fields"`
		} `json:"document"`
	}
	query := map[string]any{"structuredQuery": map[string]any{"from": []any{map[string]any{"allDescendants": true}}}}
	if err := json.Unmarshal(e.call(t, ":runQuery", query), &rows); err != nil {
		t.Fatal(err)
	}
	out := map[string]any{}
	for _, row := range rows {
		if row.Document == nil {
			continue
		}
		fields := row.Document.Fields
		if fields == nil {
			fields = map[string]any{}
		}
		_, path, _ := strings.Cut(row.Document.Name, "/documents/")
		out[path] = map[string]any{"fields": fields}
	}
	return out
}

// changed is the recorder's changed_documents: documents that differ, null for a deleted one.
func changed(t *testing.T, before, after map[string]any) any {
	t.Helper()
	out := map[string]any{}
	for path, doc := range after {
		if !same(t, before[path], doc) {
			out[path] = doc
		}
	}
	for path := range before {
		if _, ok := after[path]; !ok {
			out[path] = nil
		}
	}
	return normal(t, out)
}

// ownerKeys is every Redis key naming uid, plainly, as its sha256 or inside a base64 `cache:`
// key, in the recorder's {type, value, ttl} shape.
func ownerKeys(ctx context.Context, t *testing.T, rdb *redisx.Client, uid string, extra ...string) map[string]any {
	t.Helper()
	out := map[string]any{}
	for _, key := range scanKeys(ctx, t, rdb) {
		if key != "public-memories" && !namesOwner(key, uid) && !chatShareKey(t, key) && !slices.Contains(extra, key) {
			continue
		}
		kind, err := rdb.Do(ctx, "TYPE", key)
		if err != nil {
			t.Fatal(err)
		}
		var value any
		switch kind.Str {
		case "stream":
			value = wakeRows(t, rdb, key)
		case "string":
			text, _, getErr := rdb.Get(ctx, key)
			if getErr != nil {
				t.Fatal(getErr)
			}
			value = text
		case "set":
			members, membersErr := rdb.SMembers(ctx, key)
			if membersErr != nil {
				t.Fatal(membersErr)
			}
			if key == "public-memories" {
				members = slices.DeleteFunc(members, func(member string) bool { return !strings.Contains(member, uid) })
				if len(members) == 0 {
					continue
				}
			}
			slices.Sort(members)
			value = members
		default:
			value = map[string]any{"$type": kind.Str}
		}
		ttl, err := rdb.Do(ctx, "TTL", key)
		if err != nil {
			t.Fatal(err)
		}
		out[key] = map[string]any{"type": kind.Str, "value": value, "ttl": ttl.Int}
	}
	return out
}

func scanKeys(ctx context.Context, t *testing.T, rdb *redisx.Client) []string {
	t.Helper()
	var keys []string
	cursor := "0"
	for {
		v, err := rdb.Do(ctx, "SCAN", cursor, "COUNT", "1000")
		if err != nil || len(v.Items) != 2 {
			t.Fatalf("SCAN: %v", err)
		}
		for _, item := range v.Items[1].Items {
			keys = append(keys, item.Str)
		}
		if cursor = v.Items[0].Str; cursor == "0" {
			return keys
		}
	}
}

func namesOwner(key, uid string) bool {
	if strings.Contains(key, uid) || strings.Contains(key, hashHex(uid)) || strings.Contains(key, hashHex(uid+"-disabled")) || key == "dev_api_key:"+hashHex(hashHex(uid)[:32]) {
		return true
	}
	if encoded, ok := strings.CutPrefix(key, "cache:"); ok {
		decoded, err := base64.StdEncoding.DecodeString(encoded)
		return err == nil && strings.Contains(string(decoded), uid)
	}
	return false
}

// deleteOwnerKeys runs at cleanup, after the test's context is cancelled.
func deleteOwnerKeys(t *testing.T, rdb *redisx.Client, uid string) {
	t.Helper()
	ctx := context.WithoutCancel(t.Context())
	for key := range ownerKeys(ctx, t, rdb, uid) {
		if key == "public-memories" {
			if _, err := rdb.Do(ctx, "SREM", key, "note-"+uid); err != nil {
				t.Error(err)
			}
			continue
		}
		if _, err := rdb.Del(ctx, key); err != nil {
			t.Error(err)
		}
	}
}

// redisChanges is the recorder's redis_changes: written (value, type or a reset TTL) or deleted.
func redisChanges(t *testing.T, before, after map[string]any) map[string]any {
	t.Helper()
	out := map[string]any{}
	for key, entry := range after {
		now := asObject(entry)
		old, existed := before[key].(map[string]any)
		oldTTL, oldOK := old["ttl"].(int64)
		newTTL, newOK := now["ttl"].(int64)
		reset := oldOK && newOK && newTTL > oldTTL && oldTTL >= 0
		if !existed || !same(t, old["type"], now["type"]) || !same(t, old["value"], now["value"]) || reset {
			out[key] = entry
		}
	}
	for key := range before {
		if _, ok := after[key]; !ok {
			out[key] = nil
		}
	}
	return out
}

// redisLimiter is apid's rate limiter (cmd/apid batch.Take): the `rl:` key Python shares.
type redisLimiter struct{ redis *redisx.Client }

func (l redisLimiter) Take(ctx context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	const script = `local n = redis.call('INCR', KEYS[1])
 local ttl = redis.call('TTL', KEYS[1])
 if n == 1 or ttl < 0 then
   redis.call('EXPIRE', KEYS[1], ARGV[1])
   ttl = tonumber(ARGV[1])
 end
 return {n, ttl}`
	v, err := l.redis.Do(ctx, "EVAL", script, "1", "rl:"+limit.Name+":"+key, strconv.FormatInt(int64(limit.Window/time.Second), 10))
	if err != nil || len(v.Items) != 2 {
		return apix.Count{}, fmt.Errorf("rate counter unavailable: %w", err)
	}
	return apix.Count{Current: v.Items[0].Int, TTLSeconds: v.Items[1].Int, Max: int64(limit.Max)}, nil
}

// activityHook is cmd/apid's production ActivityHook (batch.activityHook, route-scoped mode):
// the telemetry routes' activity writer and Redis throttle keys, keyed by the same three
// headers. A route runs it only when it declares apix.AuthWithActivityHooks.
func activityHook(e env) apix.ActivityHook {
	activity := usernotificationstore.NewActivity(usernotificationstore.New(e.Docs), e.Redis, e.Clock, e.Log)
	return func(ctx context.Context, a apix.Activity) {
		if client, ok := telemetrystore.ClientActivity(a.AppPlatform, a.DeviceIDHash, a.AppVersion); ok {
			activity.Record(ctx, admitted{ctx, a.Tenant}, client)
		}
	}
}

// admitted is cmd/apid's docstore.Live for an admitted request.
type admitted struct {
	ctx    context.Context
	tenant string
}

func (a admitted) Err() error     { return a.ctx.Err() }
func (a admitted) Tenant() string { return a.tenant }

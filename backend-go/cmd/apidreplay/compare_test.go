package apidreplay

// How a Go answer is compared with the one Python recorded.

import (
	"encoding/hex"
	"encoding/json"
	"math"
	"net/http/httptest"
	"sort"
	"strings"
	"testing"
)

func responseBody(got *httptest.ResponseRecorder) any {
	if got.Body.Len() == 0 {
		return nil
	}
	if strings.Contains(got.Header().Get("Content-Type"), "json") {
		var v any
		if json.Unmarshal(got.Body.Bytes(), &v) == nil {
			return v
		}
	}
	return map[string]any{"$text": got.Body.String()}
}

// diffKeyed reports every key whose value differs, and keys only one side wrote.
func diffKeyed(t *testing.T, what string, got, want any, equal func(t *testing.T, a, b any) bool) {
	t.Helper()
	g := asObject(got)
	w := asObject(want)
	keys := map[string]bool{}
	for k := range g {
		keys[k] = true
	}
	for k := range w {
		keys[k] = true
	}
	names := make([]string, 0, len(keys))
	for k := range keys {
		names = append(names, k)
	}
	sort.Strings(names)
	if equal == nil {
		equal = same
	}
	for _, k := range names {
		gv, inGo := g[k]
		wv, inPy := w[k]
		switch {
		case !inGo:
			t.Errorf("%s %s: Python wrote %s, Go did not", what, k, compact(t, wv))
		case !inPy:
			t.Errorf("%s %s: Go wrote %s, Python did not", what, k, compact(t, gv))
		case !equal(t, gv, wv):
			t.Errorf("%s %s\n  go:     %s\n  python: %s", what, k, compact(t, gv), compact(t, wv))
		}
	}
}

func asObject(v any) map[string]any {
	if m, ok := v.(map[string]any); ok {
		return m
	}
	return map[string]any{}
}

func generationTokens(v any) any {
	for k, val := range asObject(v) {
		if strings.HasPrefix(k, "external-action-items:v1:") || strings.HasPrefix(k, "people_stats:v1:") && strings.HasSuffix(k, ":generation") {
			m := asObject(val)
			token, ok := m["value"].(string)
			if _, err := hex.DecodeString(token); ok && len(token) == 32 && err == nil {
				m["value"] = "<generation>"
			}
		}
	}
	return v
}

// sameRedisEntry allows the TTL to have run down by a second or two; type and value must match.
func sameRedisEntry(t *testing.T, a, b any) bool {
	t.Helper()
	ga, gok := a.(map[string]any)
	wa, wok := b.(map[string]any)
	if !gok || !wok {
		return same(t, a, b)
	}
	gt, gNum := ga["ttl"].(float64)
	wt, wNum := wa["ttl"].(float64)
	if !gNum || !wNum || math.Abs(gt-wt) > ttlSlack || (gt < 0) != (wt < 0) {
		return false
	}
	return same(t, ga["type"], wa["type"]) && same(t, ga["value"], wa["value"])
}

// opaqueFields are fields holding a fresh random token on each runtime, by collection: a case
// requires that the token was written, not its bytes.
var opaqueFields = map[string][]string{
	"/conversations/chat-first-e2e-capture-v1": {"home_source_version"},
	"batch_pipeline_privacy/":                  {"memo_token"},
	"/episode_links/home_feed_control":         {"generation", "policy_epoch"},
	"conversation_search_index_jobs/":          {"requested_revision"},
	"/conversations/":                          {"home_source_version", "home_display_version", "user_events_revision", "user_action_items_revision"},
}

// opaqueTokens replaces each such token with one placeholder.
func opaqueTokens(v any) any {
	for path, doc := range asObject(v) {
		if prefix, id, ok := strings.Cut(path, "/conversation_v3_end_requests/"); ok && len(id) == 20 {
			delete(asObject(v), path)
			asObject(v)[prefix+"/conversation_v3_end_requests/<id>"] = doc
		}
	}
	for path, doc := range asObject(v) {
		fields := asObject(asObject(doc)["fields"])
		for marker, names := range opaqueFields {
			if !strings.Contains(path, marker) {
				continue
			}
			for _, name := range names {
				if _, ok := fields[name]; ok {
					fields[name] = map[string]any{"stringValue": "<token>"}
				}
			}
		}
	}
	return v
}

// same compares two JSON-shaped values by their canonical encoding (sorted keys).
func same(t *testing.T, a, b any) bool {
	t.Helper()
	return compact(t, a) == compact(t, b)
}

func compact(t *testing.T, v any) string {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("encode %v: %v", v, err)
	}
	return string(b)
}

// normal is v after a JSON round trip, so recorded and observed values compare as the same
// types; nothing becomes an empty object.
func normal(t *testing.T, v any) any {
	t.Helper()
	raw, ok := v.(json.RawMessage)
	if !ok {
		raw = json.RawMessage(compact(t, v))
	}
	var out any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("decode %s: %v", raw, err)
	}
	if out == nil {
		return map[string]any{}
	}
	return out
}

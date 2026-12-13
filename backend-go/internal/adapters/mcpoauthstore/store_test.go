package mcpoauthstore

import (
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestStateExpiryAndMismatch(t *testing.T) {
	r := redistest.Open(t, os.Getenv)
	ctx := t.Context()
	s := Store{UID: redistest.Unique(t, "u"), Now: time.Now(),
		Set:  func(k, v string, d time.Duration) error { return r.SetEX(ctx, k, v, d) },
		Take: func(k string) (string, bool, error) { return r.GetDel(ctx, k) }}
	state, _, err := s.State("calendar", false)
	if err != nil {
		t.Fatal(err)
	}
	for _, provider := range []string{"other", "calendar"} {
		uid, _, e := s.Consume(provider, state, false)
		if e != nil || uid != "" {
			t.Fatal("state survived mismatch", e)
		}
	}
	state, _, err = s.State("calendar", false)
	if err != nil {
		t.Fatal(err)
	}
	if _, e := r.Do(ctx, "EXPIRE", "oauth_state:"+state, "0"); e != nil {
		t.Fatal(e)
	}
	if uid, _, e := s.Consume("calendar", state, false); e != nil || uid != "" {
		t.Fatal("expired state", e)
	}
}
func TestGrantAndTokenExpiry(t *testing.T) {
	now := time.Unix(100000, 0)
	d := Doc{"grant_id": "id", "uid": "u", "client_id": "c", "resource": "res", "scopes": []string{"memories.read"}, "expires_at": now.Add(time.Second), "revoked_at": nil}
	g := Doc{"id": "id", "uid": "u", "client_id": "c", "resource": "res", "scopes": []string{"memories.read"}, "status": "active", "revoked_at": nil}
	if !active(d, now) || !matches(g, d, now) || active(d, now.Add(time.Second)) {
		t.Fatal("expiry boundary")
	}
	g["expires_at"] = now
	if matches(g, d, now) {
		t.Fatal("expired grant")
	}
	delete(g, "expires_at")
	d["scopes"] = []string{"memories.write"}
	if matches(g, d, now) {
		t.Fatal("scope widening")
	}
}
func TestReplayBounds(t *testing.T) {
	now := time.Unix(100000, 0)
	d := Doc{"used_at": now}
	if rotation(d, now.Add(120*time.Second), "x") == nil || rotation(d, now.Add(121*time.Second), "x") != nil {
		t.Fatal("replay window")
	}
	d["replay_reissue_count"] = int64(2)
	if rotation(d, now, "x") != nil {
		t.Fatal("reissue limit")
	}
}
func TestNarrowedScopes(t *testing.T) {
	if slices.Contains(keyScopes(nil), "people.cleanup") {
		t.Fatal("opt-in default")
	}
	d := Doc{"explicit_scopes": true, "scopes": []any{"memories.read", "extra"}}
	if !slices.Equal(keyScopes(d), []string{"memories.read"}) {
		t.Fatal("scope widening")
	}
	if !slices.Contains(keyScopes(nil), "memories.write") {
		t.Fatal("compatibility defaults")
	}
}

func TestLegacyKeyProjection(t *testing.T) {
	raw := "omi_mcp_0123456789abcdef0123456789abcdef"
	d := projectKey(Doc{"key_prefix": raw, "name": raw, "app_id": raw, "hashed_key": "hidden"})
	if d["key_prefix"] != "omi_mcp_legacy" || d["name"] != "Legacy MCP API key" || d["app_id"] != "mcp-api" || d["hashed_key"] != nil {
		t.Fatal("unsafe display fields")
	}
}

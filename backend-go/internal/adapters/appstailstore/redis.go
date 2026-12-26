package appstailstore

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s Store) invalidate(ctx context.Context, id string, catalog bool) error {
	keys := []string{"apps:projection:v2:" + id}
	if !catalog {
		return s.evict(ctx, keys)
	}
	redisKeys, memoryKeys := catalogKeys()
	return s.evict(ctx, append(keys, redisKeys...), memoryKeys...)
}

// Python subscribers match memory keys, while Redis stores encoded cache keys.
func catalogKeys() (redisKeys, memoryKeys []string) {
	const approved = "get_public_approved_apps_data:v2"
	const popular = "get_popular_apps_data:v2"
	legacy := func(key string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(key)) }
	return []string{"cache:public_approved_apps:v3:zlib", legacy(approved), legacy(popular)},
		[]string{approved, approved + ":reviews=0", approved + ":reviews=1", popular}
}

func (s Store) evict(ctx context.Context, keys []string, memoryKeys ...string) error {
	for i, k := range keys {
		keys[i] = s.Prefix + k
	}
	if _, err := s.Redis.Del(ctx, keys...); err != nil {
		return err
	}
	if len(memoryKeys) == 0 {
		memoryKeys = keys
	}
	payload, err := json.Marshal(data{"event": "invalidate", "keys": memoryKeys})
	if err != nil {
		return err
	}
	_, err = s.Redis.Do(ctx, "PUBLISH", s.Prefix+"cache_invalidation", string(payload))
	return err
}

// Summary reads or mutates the single Python Redis set.
func (s Store) Summary(ctx context.Context, c apix.Call, op, id string) ([]string, bool, error) {
	if err := c.Err(); err != nil {
		return nil, false, err
	}
	key := s.Prefix + "conversation_summary_app_ids"
	if op == "summaries" {
		ids, err := s.Redis.SMembers(ctx, key)
		return append([]string{}, ids...), false, err
	}
	cmd := "SADD"
	if op == "exclude" {
		cmd = "SREM"
	}
	v, err := s.Redis.Do(ctx, cmd, key, id)
	return nil, v.Int == 1, err
}

// Enabled checks the current set even on HEAD.
func (s Store) Enabled(ctx context.Context, c apix.Call, id string) (bool, error) {
	v, err := s.Redis.Do(ctx, "SISMEMBER", s.Prefix+"users:"+c.Tenant()+":enabled_plugins", id)
	return v.Int == 1, err
}

// Enable installs the app for the owner authenticated by callback state.
func (s Store) Enable(ctx context.Context, c apix.Call, uid, id string) error {
	if err := c.Err(); err != nil {
		return err
	}
	_, err := s.Redis.Do(ctx, "SADD", s.Prefix+"users:"+uid+":enabled_plugins", id)
	return err
}

// usernameLatch is Python's claim_username_latch: a 24h latch in front of the persona docs
// that never overwrites another account's claim.
const usernameLatch = `
local current = redis.call('GET',KEYS[1])
if current and current ~= ARGV[1] then return 0 end
redis.call('SET',KEYS[1],ARGV[1],'EX',ARGV[3])
redis.call('SADD',KEYS[2],ARGV[2])
return 1`

// Username claims name for the caller, as Python's claim_username does. claimed is false,
// with nothing written, when another account's persona or in-flight claim holds it.
func (s Store) Username(ctx context.Context, c apix.Call, name string) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	rows, err := s.Docs.ScanGlobal(ctx, docstore.GroupScan{
		Collection: "plugins_data", Filters: []docstore.Filter{
			{Field: "username", Operator: "==", Value: name},
			{Field: "capabilities", Operator: "array-contains", Value: "persona"},
		},
		Fields: []string{"uid"}, Limit: 50,
	})
	if err != nil {
		return false, err
	}
	for _, row := range rows {
		if owner, isText := row.Fields["uid"].(string); isText && owner != "" && owner != c.Tenant() {
			return false, nil
		}
	}
	v, err := s.Redis.Do(ctx, "EVAL", usernameLatch, "2", s.Prefix+"username:"+name+":uid", s.Prefix+"uid:"+c.Tenant()+":usernames", c.Tenant(), name, "86400")
	return err == nil && v.Int == 1, err
}

// State binds an opaque state to this app and authenticated owner.
func (s Store) State(ctx context.Context, c apix.Call, state, id string) error {
	if err := c.Err(); err != nil {
		return err
	}
	b, err := json.Marshal(data{"app_id": id, "uid": c.Tenant()})
	if err != nil {
		return err
	}
	return s.Redis.SetEX(ctx, s.Prefix+"mcp_oauth_state:"+state, string(b), 10*time.Minute)
}

// Consume takes the state exactly once, even on a malformed record.
func (s Store) Consume(ctx context.Context, c apix.Call, state string) (string, string, error) {
	if err := c.Err(); err != nil {
		return "", "", err
	}
	if state == "" {
		return "", "", nil
	}
	raw, ok, err := s.Redis.GetDel(ctx, s.Prefix+"mcp_oauth_state:"+state)
	if err != nil || !ok {
		return "", "", err
	}
	var d data
	if !json.Valid([]byte(raw)) {
		return "", "", nil
	}
	if e := json.Unmarshal([]byte(raw), &d); e != nil {
		d = nil
	}
	return str(d, "app_id"), str(d, "uid"), nil
}

// Claim reserves the verified transport nonce digest until grant expiry.
func (s Store) Claim(ctx context.Context, c apix.Call, digest string, ttl time.Duration) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	return s.Redis.Claim(ctx, s.Prefix+"omi-plugin-transport:nonce:"+digest, rand.Text(), ttl)
}

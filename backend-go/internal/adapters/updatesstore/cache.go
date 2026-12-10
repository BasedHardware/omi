// Package updatesstore implements the updates unit's stores: the release-list and channel
// pointer caches in Redis, shared with the Python backend key for key, and (once the
// document store offers non-tenant transactions) the release documents in Firestore.
//
// Nothing in Redis here is a record: every value is a copy of something GitHub or Firestore
// holds, and a cache entry is never evidence for a write.
package updatesstore

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// cache is Python's "generic cache": the value of path lives at "cache:" + base64(path) as
// JSON text.
type cache struct {
	redis *redisx.Client
	// namespace is prepended to every path. It is empty in a deployment, where the keys must
	// be Python's; tests set it so runs sharing one server never share keys.
	namespace string
}

func (c cache) key(path string) string {
	return "cache:" + base64.StdEncoding.EncodeToString([]byte(c.namespace+path))
}

// get reads a path. ok is false when the key is absent.
func (c cache) get(ctx context.Context, path string) (payload string, ok bool, err error) {
	return c.redis.Get(ctx, c.key(path))
}

// set writes a path with a lifetime, replacing any value.
func (c cache) set(ctx context.Context, path, payload string, ttl time.Duration) error {
	_, err := c.redis.Do(ctx, "SET", c.key(path), payload, "EX", redisx.Itoa(int64(ttl/time.Second)))
	return err
}

// del removes a path; removing an absent path is not an error.
func (c cache) del(ctx context.Context, path string) error {
	_, err := c.redis.Do(ctx, "DEL", c.key(path))
	return err
}

func encodeList(raw []json.RawMessage) (string, error) {
	if raw == nil {
		raw = []json.RawMessage{}
	}
	data, err := json.Marshal(raw)
	return string(data), err
}

// decodeList reads a cached release list. ok is false when the payload is not a JSON list,
// which is treated as a miss, never as an empty list.
func decodeList(payload string) (raw []json.RawMessage, ok bool) {
	if err := json.Unmarshal([]byte(payload), &raw); err != nil || raw == nil {
		return nil, false
	}
	return raw, true
}

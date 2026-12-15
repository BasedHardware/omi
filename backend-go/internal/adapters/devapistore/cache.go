package devapistore

import (
	"context"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const fillScript = `
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[1])
return 1
`

type redisCommands interface {
	Do(context.Context, ...string) (redisx.Value, error)
}

// Cache is the shared credential cache and its revocation fence.
type Cache struct{ client redisCommands }

// NewCache wires the shared Redis client.
func NewCache(client *redisx.Client) Cache {
	if client == nil {
		return Cache{}
	}
	return Cache{client: client}
}

type markerState uint8

const (
	unknown markerState = iota
	active
	revoked
)

func markerKey(hash string) string  { return "api_key:revoked:dev:" + hash }
func contextKey(hash string) string { return "dev_api_key:" + hash }

func (c Cache) marker(ctx context.Context, hash string) markerState {
	reply, err := c.client.Do(ctx, "GET", markerKey(hash))
	switch {
	case err != nil:
		return unknown
	case reply.Nil:
		return active
	case reply.Str != "":
		return revoked
	default:
		return unknown
	}
}

func (c Cache) read(ctx context.Context, hash string) (credential, markerState, bool) {
	if state := c.marker(ctx, hash); state != active {
		return credential{}, state, false
	}
	reply, err := c.client.Do(ctx, "GET", contextKey(hash))
	if err != nil {
		return credential{}, unknown, false
	}
	if reply.Nil || reply.Str == "" {
		return credential{}, active, false
	}
	var data map[string]any
	if json.Unmarshal([]byte(reply.Str), &data) != nil || data == nil {
		// A payload that is not a JSON object disables the positive cache for this request,
		// so it is neither used nor refilled (api_key_cache.py:93-115, dev_api_key.py:245-249).
		return credential{}, unknown, false
	}
	key, valid := decodeCache(data)
	return key, active, valid
}

// fill writes the positive entry unless the marker exists. It returns the Redis error, and
// otherwise active for a written entry, revoked for a refused one, unknown for any other reply.
func (c Cache) fill(ctx context.Context, hash string, key credential) (markerState, error) {
	payload, err := json.Marshal(key)
	if err != nil {
		return unknown, err
	}
	reply, err := c.client.Do(ctx, "EVAL", fillScript, "2", markerKey(hash), contextKey(hash), "3600", string(payload))
	if err != nil {
		return unknown, err
	}
	if reply.Nil || reply.Str != "" || reply.Items != nil {
		return unknown, nil
	}
	switch reply.Int {
	case 0:
		return revoked, nil
	case 1:
		return active, nil
	default:
		return unknown, nil
	}
}

package taskspacestailstore

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/taskspacestail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type state struct {
	Owner   string `json:"uid"`
	App     string `json:"app_key"`
	Created string `json:"created_at"`
}

// Issue stores a random, short-lived authorization state.
func (s Store) Issue(ctx context.Context, c apix.Call, app string) (string, error) {
	if err := c.Err(); err != nil {
		return "", err
	}
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	token := base64.RawURLEncoding.EncodeToString(b[:])
	data, err := json.Marshal(state{c.Tenant(), app, s.Clock.Now().UTC().Format(time.RFC3339Nano)})
	if err != nil {
		return "", err
	}
	return token, s.Redis.SetEX(ctx, "oauth_state:"+token, string(data), 10*time.Minute)
}

// Only Consume can mint a grant, using the single-use provider-bound record.
type grant struct {
	store      Store
	owner, app string
}
type callbackLive struct {
	owner string
	check func() error
}

func (l callbackLive) Tenant() string { return l.owner }
func (l callbackLive) Err() error     { return l.check() }
func (g grant) Owner() string         { return g.owner }
func (g grant) Persist(ctx context.Context, c apix.Call, v api.Integration) error {
	return g.store.save(ctx, callbackLive{g.owner, c.Err}, g.app, v)
}

// Consume atomically redeems one state and checks its owner's deletion marker.
func (s Store) Consume(ctx context.Context, c apix.Call, app, token string) (api.Grant, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	raw, ok, err := s.Redis.GetDel(ctx, "oauth_state:"+token)
	if err != nil {
		return nil, err
	}
	var data state
	if !json.Valid([]byte(raw)) {
		raw = strings.ReplaceAll(raw, "'", "\"")
	}
	if !ok || json.Unmarshal([]byte(raw), &data) != nil || data.App != app || data.Owner == "" {
		return nil, api.InvalidStateError{}
	}
	live := callbackLive{data.Owner, c.Err}
	if err = s.Docs.FencedRead(ctx, live, data.Owner, func(*docstore.Tx) error { return nil }); err != nil {
		return nil, err
	}
	return grant{s, data.Owner, app}, nil
}

// Take implements the shell fixed window, repairing missing expirations atomically.
func (s Store) Take(ctx context.Context, l apix.RateLimit, key string) (apix.Count, error) {
	const script = `local n=redis.call('INCR',KEYS[1])
 local ttl=redis.call('TTL',KEYS[1])
 if ttl<0 then redis.call('EXPIRE',KEYS[1],ARGV[1]);ttl=tonumber(ARGV[1]) end
 return {n,ttl}`
	result, err := s.Redis.Do(ctx, "EVAL", script, "1", "rl:"+l.Name+":"+key, strconv.FormatInt(int64(l.Window/time.Second), 10))
	if err != nil {
		return apix.Count{}, err
	}
	if len(result.Items) != 2 {
		return apix.Count{}, errors.New("unexpected rate response")
	}
	return apix.Count{Current: result.Items[0].Int, TTLSeconds: result.Items[1].Int, Max: int64(l.Max)}, nil
}

// SnapshotLimit spends the selected snapshot budget for the authenticated tenant.
func (s Store) SnapshotLimit(ctx context.Context, c apix.Call, l apix.RateLimit) (apix.Count, error) {
	if err := c.Err(); err != nil {
		return apix.Count{}, err
	}
	return s.Take(ctx, l, c.Tenant())
}

package firebaseauth

import (
	"context"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	jose "github.com/go-jose/go-jose/v4"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	// defaultKeysTTL applies when the JWKS response has no usable max-age.
	defaultKeysTTL = time.Hour
	minKeysTTL     = time.Minute
	maxKeysTTL     = 24 * time.Hour
	minRSABits     = 2048
)

// keyCache holds the JWKS by kid. One fetch runs at a time and every caller that needs it
// waits on that one fetch, so expiry or a rotated kid never fans out into a burst of
// requests. A kid the fresh cache does not hold forces at most one refresh per cooldown.
type keyCache struct {
	url      string
	http     *http.Client
	clock    clock.Clock
	cooldown time.Duration
	backoff  time.Duration
	maxBytes int64

	mu sync.Mutex
	// keys maps kid to its *rsa.PublicKey. Replaced whole on each successful fetch.
	keys map[string]any
	// expires is when keys stop being fresh. Zero before the first fetch.
	expires time.Time
	// forcedAt is when an unknown kid last forced a refresh. Zero if never.
	forcedAt time.Time
	// failedAt is when the last fetch failed. Zero after a success.
	failedAt time.Time
	// inflight is the running fetch, or nil.
	inflight *keyFetch
}

// keyFetch is one JWKS request that any number of callers wait on.
type keyFetch struct {
	done chan struct{}
	err  error
}

// lookup returns the public key for kid, fetching the JWKS when the cache is stale or does
// not know kid. It fails closed: without fresh keys it never returns one.
func (c *keyCache) lookup(ctx context.Context, kid string) (any, error) {
	call, key, err := c.plan(ctx, kid)
	if call == nil {
		return key, err
	}
	select {
	case <-call.done:
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	return c.settle(kid, call.err)
}

// plan answers kid from the cache when it can. Otherwise it joins the running fetch or
// starts one, and returns the fetch to wait on.
func (c *keyCache) plan(ctx context.Context, kid string) (*keyFetch, any, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	now := c.clock.Now()
	fresh := now.Before(c.expires)
	if key, ok := c.keys[kid]; ok && fresh {
		return nil, key, nil
	}
	if c.inflight != nil {
		return c.inflight, nil, nil
	}
	if !c.failedAt.IsZero() && now.Before(c.failedAt.Add(c.backoff)) {
		return nil, nil, fmt.Errorf("%w: last fetch failed within the backoff", ErrKeysUnavailable)
	}
	if fresh {
		if !c.forcedAt.IsZero() && now.Before(c.forcedAt.Add(c.cooldown)) {
			return nil, nil, reject(ReasonKeyUnknown)
		}
		c.forcedAt = now
	}
	call := &keyFetch{done: make(chan struct{})}
	c.inflight = call
	// The fetch is shared, so one caller's cancellation must not fail it for the others.
	// The http client's timeout bounds it.
	go c.run(context.WithoutCancel(ctx), call)
	return call, nil, nil
}

// run performs one fetch and publishes its result.
func (c *keyCache) run(ctx context.Context, call *keyFetch) {
	keys, ttl, err := c.fetch(ctx)
	c.mu.Lock()
	now := c.clock.Now()
	if err != nil {
		c.failedAt = now
	} else {
		c.keys = keys
		c.expires = now.Add(ttl)
		c.failedAt = time.Time{}
	}
	call.err = err
	c.inflight = nil
	c.mu.Unlock()
	close(call.done)
}

// settle answers kid once the fetch it waited on has finished.
func (c *keyCache) settle(kid string, fetchErr error) (any, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	fresh := c.clock.Now().Before(c.expires)
	if key, ok := c.keys[kid]; ok && fresh {
		return key, nil
	}
	if fetchErr != nil || !fresh {
		return nil, fmt.Errorf("%w: %w", ErrKeysUnavailable, errors.Join(fetchErr, errors.New("no fresh keys")))
	}
	return nil, reject(ReasonKeyUnknown)
}

// fetch requests the JWKS and returns its usable keys and how long they stay fresh.
func (c *keyCache) fetch(ctx context.Context) (map[string]any, time.Duration, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.url, http.NoBody)
	if err != nil {
		return nil, 0, fmt.Errorf("build jwks request: %w", err)
	}
	req.Header.Set("Accept", "application/json")
	resp, err := c.http.Do(req)
	if err != nil {
		return nil, 0, fmt.Errorf("jwks request: %w", err)
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, c.maxBytes+1))
	if closeErr := resp.Body.Close(); err != nil && closeErr != nil {
		err = errors.Join(err, closeErr)
	}
	if err != nil {
		return nil, 0, fmt.Errorf("read jwks: %w", err)
	}
	if resp.StatusCode != http.StatusOK {
		return nil, 0, fmt.Errorf("jwks status %d", resp.StatusCode)
	}
	if int64(len(body)) > c.maxBytes {
		return nil, 0, fmt.Errorf("jwks body over %d bytes", c.maxBytes)
	}
	keys, err := parseKeys(body)
	if err != nil {
		return nil, 0, err
	}
	return keys, cacheTTL(resp.Header), nil
}

// parseKeys keeps each RS256 signing key of at least 2048 bits that has a kid. A key it
// cannot use is skipped rather than failing the set; a set with no usable key is an error.
func parseKeys(body []byte) (map[string]any, error) {
	var set struct {
		Keys []json.RawMessage `json:"keys"`
	}
	if err := json.Unmarshal(body, &set); err != nil {
		return nil, fmt.Errorf("decode jwks: %w", err)
	}
	keys := make(map[string]any, len(set.Keys))
	for _, raw := range set.Keys {
		var jwk jose.JSONWebKey
		if jwk.UnmarshalJSON(raw) != nil || !usable(&jwk) {
			continue
		}
		if _, dup := keys[jwk.KeyID]; !dup {
			keys[jwk.KeyID] = jwk.Key
		}
	}
	if len(keys) == 0 {
		return nil, errors.New("jwks has no usable RS256 key")
	}
	return keys, nil
}

func usable(jwk *jose.JSONWebKey) bool {
	pub, ok := jwk.Key.(*rsa.PublicKey)
	return ok && jwk.Valid() && jwk.KeyID != "" &&
		(jwk.Use == "" || jwk.Use == "sig") &&
		(jwk.Algorithm == "" || jwk.Algorithm == string(jose.RS256)) &&
		pub.N.BitLen() >= minRSABits
}

// cacheTTL reads max-age from Cache-Control, less the Age header, clamped to between a
// minute and a day. A missing or unreadable max-age gives an hour.
func cacheTTL(h http.Header) time.Duration {
	maxAge, ok := directiveSeconds(h.Get("Cache-Control"), "max-age")
	if !ok {
		return defaultKeysTTL
	}
	if age, err := strconv.ParseInt(strings.TrimSpace(h.Get("Age")), 10, 64); err == nil && age > 0 {
		maxAge -= age
	}
	return min(max(time.Duration(maxAge)*time.Second, minKeysTTL), maxKeysTTL)
}

// directiveSeconds finds name=N in a Cache-Control value. N must be a non-negative integer.
func directiveSeconds(value, name string) (int64, bool) {
	for part := range strings.SplitSeq(value, ",") {
		key, arg, found := strings.Cut(strings.TrimSpace(part), "=")
		if !found || !strings.EqualFold(strings.TrimSpace(key), name) {
			continue
		}
		seconds, err := strconv.ParseInt(strings.Trim(strings.TrimSpace(arg), `"`), 10, 64)
		if err != nil || seconds < 0 || seconds > int64(maxKeysTTL/time.Second)*365 {
			return 0, false
		}
		return seconds, true
	}
	return 0, false
}

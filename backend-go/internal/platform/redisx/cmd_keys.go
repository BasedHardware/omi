package redisx

import (
	"context"
	"math"
	"time"
)

// The key commands the HTTP units need, typed over Do. They keep Python's key names and
// semantics (redis-py's setex, set(nx=True, ex=...), getdel, delete, incr, expire, ttl), so
// both runtimes can share a key during a ramp. A Redis value is a cache or a counter, never
// the record of custody, money or deletion.
//
// A write that fails with KindTransient may have been applied: the caller decides whether
// repeating it is safe (SetEX and Del are; Incr is not).

// SetEX sets key to value with a time to live. ttl is rounded up to a whole second and must
// be positive.
func (c *Client) SetEX(ctx context.Context, key, value string, ttl time.Duration) error {
	seconds, err := wholeSeconds(ttl)
	if err != nil {
		return err
	}
	v, err := c.Do(ctx, "SET", key, value, "EX", seconds)
	if err != nil {
		return err
	}
	return expectOK(v)
}

// SetNX sets key to value with a time to live only if the key is absent. set is false, with
// no error, when another writer holds the key: this is the first-writer-wins primitive behind
// Python's set(key, value, ex=ttl, nx=True).
func (c *Client) SetNX(ctx context.Context, key, value string, ttl time.Duration) (set bool, err error) {
	seconds, err := wholeSeconds(ttl)
	if err != nil {
		return false, err
	}
	v, err := c.Do(ctx, "SET", key, value, "EX", seconds, "NX")
	if err != nil {
		return false, err
	}
	if v.Nil {
		return false, nil
	}
	return true, expectOK(v)
}

// GetDel reads a string key and deletes it in one step, so a one-time value is handed to
// exactly one caller. ok is false when the key is absent.
func (c *Client) GetDel(ctx context.Context, key string) (value string, ok bool, err error) {
	v, err := c.Do(ctx, "GETDEL", key)
	if err != nil {
		return "", false, err
	}
	if v.Nil {
		return "", false, nil
	}
	if v.Items != nil {
		return "", false, unexpected()
	}
	return v.Str, true, nil
}

// Del deletes keys and returns how many existed. At least one key is required.
func (c *Client) Del(ctx context.Context, keys ...string) (int64, error) {
	if len(keys) == 0 {
		return 0, &CallError{Kind: KindRejected, Code: "EMPTY"}
	}
	return c.integer(ctx, append([]string{"DEL"}, keys...)...)
}

// Incr adds one to the integer at key, creating it at 1, and returns the new value. A new key
// has no time to live until Expire sets one.
func (c *Client) Incr(ctx context.Context, key string) (int64, error) {
	return c.integer(ctx, "INCR", key)
}

// Expire sets a key's time to live, rounded up to a whole second. set is false when the key
// does not exist.
func (c *Client) Expire(ctx context.Context, key string, ttl time.Duration) (set bool, err error) {
	seconds, err := wholeSeconds(ttl)
	if err != nil {
		return false, err
	}
	n, err := c.integer(ctx, "EXPIRE", key, seconds)
	return n == 1, err
}

// TTL reads a key's remaining time to live. exists is false when the key is absent; expires
// is false when the key exists and never expires, and ttl is then zero.
func (c *Client) TTL(ctx context.Context, key string) (ttl time.Duration, exists, expires bool, err error) {
	n, err := c.integer(ctx, "TTL", key)
	switch {
	case err != nil:
		return 0, false, false, err
	case n == -2:
		return 0, false, false, nil
	case n == -1:
		return 0, true, false, nil
	case n > math.MaxInt64/int64(time.Second):
		// Redis stores whole seconds beyond the range of a Duration.
		return time.Duration(math.MaxInt64), true, true, nil
	case n < 0:
		return 0, false, false, unexpected()
	}
	return time.Duration(n) * time.Second, true, true, nil
}

// integer runs a command whose reply is an integer. Value cannot tell an integer reply from
// an empty string, so only a reply that carries text, a nil or an array is refused.
func (c *Client) integer(ctx context.Context, args ...string) (int64, error) {
	v, err := c.Do(ctx, args...)
	if err != nil {
		return 0, err
	}
	if v.Nil || v.Items != nil || v.Str != "" {
		return 0, unexpected()
	}
	return v.Int, nil
}

func expectOK(v Value) error {
	if v.Nil || v.Items != nil || v.Str != "OK" {
		return unexpected()
	}
	return nil
}

// unexpected is a reply of a shape the command cannot produce: the same error Get returns.
func unexpected() error { return &CallError{Kind: KindRejected, Code: "UNEXPECTED"} }

// wholeSeconds formats a time to live as Redis seconds, rounding a fraction up so a key never
// expires sooner than asked. A zero or negative duration is refused here: Redis would answer
// with an error, and a caller that computed a past expiry meant "do not store".
func wholeSeconds(ttl time.Duration) (string, error) {
	if ttl <= 0 {
		return "", &CallError{Kind: KindRejected, Code: "TTL"}
	}
	seconds := int64(ttl / time.Second)
	if ttl%time.Second != 0 {
		seconds++
	}
	return Itoa(seconds), nil
}

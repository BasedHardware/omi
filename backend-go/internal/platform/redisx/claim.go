package redisx

import (
	"context"
	"crypto/rand"
	"errors"
	"time"
)

// A transient failure may hide a write that was applied. Without the second look below, a
// lost reply locks the key against everyone, its holder included, until the key expires.
// backend/database/redis_claims.py is the same pattern for the keys both runtimes share.

func transientError(err error) bool {
	failure, ok := errors.AsType[*CallError](err)
	return ok && failure.Kind == KindTransient
}

// Claim takes key for token if the key is absent. token must be unique to this call. After a
// transient failure the same SET is sent once more: finding our own token means we hold the key.
func (c *Client) Claim(ctx context.Context, key, token string, ttl time.Duration) (claimed bool, err error) {
	claimed, err = c.SetNX(ctx, key, token, ttl)
	if !transientError(err) {
		return claimed, err
	}
	if claimed, err = c.SetNX(ctx, key, token, ttl); err != nil || claimed {
		return claimed, err
	}
	holder, _, err := c.Get(ctx, key)
	return err == nil && holder == token, err
}

const claimMember = `if redis.call('SADD', KEYS[1], ARGV[1]) == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[3])
    redis.call('SET', KEYS[2], ARGV[2], 'EX', 60)
    return 1
end
return redis.call('GET', KEYS[2]) == ARGV[2] and 1 or 0`

// ClaimMember is Claim for one member of the set at key: true when this call added it.
func (c *Client) ClaimMember(ctx context.Context, key, member string, ttl time.Duration) (claimed bool, err error) {
	seconds, err := wholeSeconds(ttl)
	if err != nil {
		return false, err
	}
	command := []string{"EVAL", claimMember, "2", key, key + ":claim:" + member, member, rand.Text(), seconds}
	n, err := c.integer(ctx, command...)
	if transientError(err) {
		n, err = c.integer(ctx, command...)
	}
	return n == 1, err
}

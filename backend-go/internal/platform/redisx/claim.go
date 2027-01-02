package redisx

import (
	"context"
	"crypto/rand"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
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

// releaseLimit bounds taking back a member claim whose outcome never arrived.
const releaseLimit = 2 * time.Second

// claimMember refuses a token that releaseMember already gave up, so a copy of the command
// that the server runs late cannot take the member again.
const claimMember = `if redis.call('GET', KEYS[2]) == 'released:' .. ARGV[2] then
    return 0
end
if redis.call('SADD', KEYS[1], ARGV[1]) == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[3])
    redis.call('SET', KEYS[2], ARGV[2], 'EX', 60)
    return 1
end
return redis.call('GET', KEYS[2]) == ARGV[2] and 1 or 0`

// releaseMember removes the member only while the claim key still names this token, so it never
// takes a claim from another caller. Running it again changes nothing.
const releaseMember = `local holder = redis.call('GET', KEYS[2])
if holder and holder ~= ARGV[2] then
    return 0
end
if holder then
    redis.call('SREM', KEYS[1], ARGV[1])
end
redis.call('SET', KEYS[2], 'released:' .. ARGV[2], 'EX', 60)
return 1`

// ClaimMember is Claim for one member of the set at key: true when this call added it. The set
// outlives the 60 s claim key, so an error must not leave the member behind: nobody could claim
// it again until the set expires. A call that cannot learn its outcome therefore takes its own
// claim back before it returns the error. Only a Redis that stays unreachable for releaseLimit
// can still keep the member; the release failure is then part of the error.
func (c *Client) ClaimMember(ctx context.Context, key, member string, ttl time.Duration) (claimed bool, err error) {
	seconds, err := wholeSeconds(ttl)
	if err != nil {
		return false, err
	}
	claimKey, token := key+":claim:"+member, rand.Text()
	command := []string{"EVAL", claimMember, "2", key, claimKey, member, token, seconds}
	n, err := c.integer(ctx, command...)
	if !transientError(err) {
		return n == 1, err
	}
	if n, err = c.integer(ctx, command...); err != nil {
		return false, errors.Join(err, c.releaseMember(ctx, key, claimKey, member, token))
	}
	return n == 1, nil
}

// releaseMember repeats the release until the server answers or releaseLimit passes. It has its
// own deadline: the caller's context may be the reason the claim's reply was lost.
func (c *Client) releaseMember(ctx context.Context, key, claimKey, member, token string) error {
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), releaseLimit)
	defer cancel()
	for pause := 20 * time.Millisecond; ; pause *= 2 {
		_, err := c.integer(cleanup, "EVAL", releaseMember, "2", key, claimKey, member, token)
		if !transientError(err) {
			return err
		}
		select {
		case <-cleanup.Done():
			return err
		case <-clock.System{}.After(pause):
		}
	}
}

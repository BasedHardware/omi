package actionitemstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// The writer-ticket protocol of backend/database/action_item_versions.py, script for script.
// A ticket is a random id in the hash {key}:writers, held from before a commit until after
// it. While any ticket is held the page-cache version reads "!busy", so no cached page is
// served or stored across a write. A reply that cannot be trusted poisons the hash, which
// keeps the version busy: the cache fails closed.
const (
	ticketBegin = `
redis.call('SET', KEYS[1], '!busy')
if redis.call('HGET', KEYS[2], 'poison') then return 0 end
redis.call('HSET', KEYS[2], ARGV[1], '1')
return 1
`
	ticketEnd = `
redis.call('SET', KEYS[1], '!busy')
if not redis.call('HGET', KEYS[2], ARGV[1]) or ARGV[2] ~= '1' then
    redis.call('HSET', KEYS[2], 'poison', '1')
end
redis.call('HDEL', KEYS[2], ARGV[1])
if redis.call('HLEN', KEYS[2]) == 0 then
    redis.call('SET', KEYS[1], ARGV[3], 'EX', ARGV[4])
end
`
	// versionTTL is how long a version and the list-version counter live: far longer than
	// any cached page, so a counter can never restart under a live entry.
	versionTTL = 7 * 24 * time.Hour
	// releaseLimit bounds releasing a ticket after the request's context has ended.
	releaseLimit = 2 * time.Second
)

// TicketKey is the Redis key of an owner's page-cache version. The writers hash is this key
// plus ":writers". Python writers of the same collection use the same two keys.
func TicketKey(uid string) string {
	sum := sha256.Sum256([]byte(uid))
	return "external-action-items:v1:{" + hex.EncodeToString(sum[:]) + "}"
}

// ListVersionKey is the Redis key of an owner's list-cache version counter.
func ListVersionKey(uid string) string { return "ail:ver:" + uid }

// ticket is one held writer ticket. admitted is false when Redis did not confirm it.
type ticket struct {
	token    string
	admitted bool
}

func randomHex() string {
	raw := make([]byte, 16)
	// A failed read leaves a zero token, which is still a valid hash field: the protocol
	// needs the token to be distinct, not secret, and finishing a duplicate poisons the cache.
	if _, err := rand.Read(raw); err != nil {
		clear(raw)
	}
	return hex.EncodeToString(raw)
}

func (s *Store) bounded(ctx context.Context) (context.Context, context.CancelFunc) {
	return context.WithTimeout(ctx, s.cfg.RedisTimeout)
}

// beginTicket takes a writer ticket. A Redis failure is not an error for the write: the
// ticket is recorded as unconfirmed and finishing it poisons the cache, as Python does.
func (s *Store) beginTicket(ctx context.Context, uid string) ticket {
	t := ticket{token: randomHex()}
	bounded, cancel := s.bounded(ctx)
	defer cancel()
	key := TicketKey(uid)
	reply, err := s.redis.Do(bounded, "EVAL", ticketBegin, "2", key, key+":writers", t.token)
	t.admitted = err == nil && reply.Int == 1
	return t
}

// finishTicket releases a ticket and, when it was the last one, publishes a new version.
// It runs after the commit whatever its outcome, on its own deadline, so a cancelled
// request cannot leave its ticket behind. A Redis failure is tolerated: the ticket then
// stays in the hash and the version stays busy, which fails closed.
func (s *Store) finishTicket(ctx context.Context, uid string, t ticket) {
	cleanup, cancel := pg.Cleanup(ctx, releaseLimit)
	defer cancel()
	key := TicketKey(uid)
	admitted := "0"
	if t.admitted {
		admitted = "1"
	}
	// The reply carries nothing: a lost release is the fail-closed case described above.
	if _, err := s.redis.Do(cleanup, "EVAL", ticketEnd, "2", key, key+":writers", t.token, admitted,
		randomHex(), redisx.Itoa(int64(versionTTL/time.Second))); err != nil {
		return
	}
}

// bumpListVersion invalidates every cached list page of the owner: one INCR, then the
// counter's expiry. A failure is tolerated: pages then live until their short TTL.
func (s *Store) bumpListVersion(ctx context.Context, uid string) {
	cleanup, cancel := pg.Cleanup(ctx, releaseLimit)
	defer cancel()
	key := ListVersionKey(uid)
	if _, err := s.redis.Do(cleanup, "INCR", key); err != nil {
		return
	}
	if _, err := s.redis.Do(cleanup, "EXPIRE", key, redisx.Itoa(int64(versionTTL/time.Second))); err != nil {
		return
	}
}

// Invalidator lets another Go writer of the action-items collection keep the two caches
// honest: it must bracket its commit with Begin and the returned release, exactly as this
// package's own writes do.
type Invalidator struct{ store *Store }

// Invalidator returns the cache-coherence bracket for writers outside this package.
func (s *Store) Invalidator() Invalidator { return Invalidator{store: s} }

// BumpListVersion expires list pages without taking an external writer ticket.
func (i Invalidator) BumpListVersion(ctx context.Context, uid string) {
	i.store.bumpListVersion(ctx, uid)
}

// Begin takes a writer ticket for uid. Call the returned function after the commit,
// whatever its outcome, with whether a document changed.
func (i Invalidator) Begin(ctx context.Context, uid string) func(ctx context.Context, changed bool) {
	held := i.store.beginTicket(ctx, uid)
	return func(ctx context.Context, changed bool) {
		i.store.finishTicket(ctx, uid, held)
		if changed {
			i.store.bumpListVersion(ctx, uid)
		}
	}
}

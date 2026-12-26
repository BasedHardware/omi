package synchttp

import (
	"context"
	"encoding/base64"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Operations is implemented by syncstore.Store. T is the transaction scoped
// to one call of the composition root's docstore.Fenced or FencedRead.
type Operations[T any] interface {
	Load(T, string, string, string, any) (bool, error)
	Claim(T, string, string, string, fields) (bool, error)
	End(T, string, string, fields) (bool, string, error)
	RecordEnd(T, string, string, fields, float64) error
}

// Fence must run its callback inside the authenticated tenant's transaction.
type Fence[T any] func(context.Context, apix.Call, func(T) error) error

// Fenced combines the store operations with the read and write fences.
type Fenced[T any] struct {
	Ops         Operations[T]
	Read, Write Fence[T]
	LedgerClock clock.Clock
}

func guarded[T any](ctx context.Context, c apix.Call, fence Fence[T], op func(T) (bool, error)) (bool, error) {
	var ok bool
	err := fence(ctx, c, func(tx T) error {
		var e error
		ok, e = op(tx)
		return e
	})
	return ok && err == nil, err
}

// Check rechecks deletion after a long poll.
func (f Fenced[T]) Check(ctx context.Context, c apix.Call) error {
	return f.Read(ctx, c, func(T) error { return nil })
}

// Load performs a fenced read.
func (f Fenced[T]) Load(ctx context.Context, c apix.Call, col, id string, dst any) (bool, error) {
	owner := c.Tenant()
	return guarded(ctx, c, f.Read, func(tx T) (bool, error) { return f.Ops.Load(tx, owner, col, id, dst) })
}

// Claim conditionally persists a lease or receipt.
func (f Fenced[T]) Claim(ctx context.Context, c apix.Call, id, expected string, row fields) (bool, error) {
	owner := c.Tenant()
	return guarded(ctx, c, f.Write, func(tx T) (bool, error) { return f.Ops.Claim(tx, owner, id, expected, row) })
}

// End updates an existing recording session.
func (f Fenced[T]) End(ctx context.Context, c apix.Call, id string, row fields) (bool, error) {
	owner := c.Tenant()
	var conversation string
	bound, err := guarded(ctx, c, f.Write, func(tx T) (bool, error) {
		ok, conv, e := f.Ops.End(tx, owner, id, row)
		conversation = conv
		return ok, e
	})
	if err != nil || conversation == "" || f.LedgerClock == nil {
		return bound, err
	}
	// Ledger measurement is best effort after the session has committed.
	f.measureEnd(ctx, c, owner, conversation, row)
	return bound, nil
}

func (f Fenced[T]) measureEnd(ctx context.Context, c apix.Call, owner, conversation string, row fields) {
	if err := f.Write(ctx, c, func(tx T) error {
		return f.Ops.RecordEnd(tx, owner, conversation, row, float64(f.LedgerClock.Now().UnixMicro())/1e6)
	}); err != nil {
		return
	}
}

// RedisCache uses an atomic Redis script via a request-scoped command port.
type RedisCache struct {
	Stage string
	Eval  func(context.Context, apix.Call, string, string, ...string) (int64, error)
}

// Poll reserves one of forty polls across all jobs in a twenty-second window.
func (r RedisCache) Poll(ctx context.Context, c apix.Call) (bool, error) {
	policy := "sync_job_poll"
	if r.Stage != "" && r.Stage != "prod" {
		policy = r.Stage + ":" + policy
	}
	n, err := r.Eval(ctx, c, `local n=tonumber(redis.call('GET',KEYS[1]) or 0)
local admitted=0
if n<40 then
    n=redis.call('INCR',KEYS[1])
    admitted=1
end
if n==1 or redis.call('TTL',KEYS[1])<0 then redis.call('EXPIRE',KEYS[1],20) end
return admitted`, "rl:"+policy+":"+c.Tenant())
	return n == 1, err
}

// Manifest binds one immutable file set per conversation for six hours.
func (r RedisCache) Manifest(ctx context.Context, c apix.Call, id, hash string) (bool, error) {
	n, err := r.Eval(ctx, c, `if redis.call('SET',KEYS[1],ARGV[1],'NX','EX',21600) then return 1 end
if redis.call('GET',KEYS[1])==ARGV[1] then return 1 end
return 0`, "sync_capture_manifest:"+c.Tenant()+":"+id, hash)
	return n == 1, err
}

// Coverage returns -1 for admission. A denial can have zero seconds left.
func (r RedisCache) Coverage(ctx context.Context, c apix.Call) (int, error) {
	n, err := r.Eval(ctx, c, `local n=redis.call('INCR',KEYS[1])
local ttl=redis.call('TTL',KEYS[1])
if n==1 or ttl<0 then redis.call('EXPIRE',KEYS[1],60); ttl=60 end
if n>60 then return ttl end
return -1`, "rl:"+coveragePolicy+":"+c.Tenant())
	return int(n), err
}

// WaitHint checks only the invitation memo. The subsequent probe checks custody.
func (r RedisCache) WaitHint(ctx context.Context, c apix.Call, id string) (bool, error) {
	key := "cache:" + base64.StdEncoding.EncodeToString([]byte("sync:record_wait:v1:"+c.Tenant()+":"+id))
	n, err := r.Eval(ctx, c, `local memo=redis.call('GET',KEYS[1])
if memo and cjson.decode(memo).reason=='reservation_pending' then return 1 end
return 0`, key)
	return n == 1, err
}

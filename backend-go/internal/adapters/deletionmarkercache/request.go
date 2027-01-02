package deletionmarkercache

import (
	"context"
	"sync"
	"time"
)

// confirmScript answers 1 while no marker writer has started since generation ARGV[1] was
// read: every writer's _BEGIN replaces the generation before it writes the marker.
const confirmScript = `
if redis.call('SCARD', KEYS[2]) == 0 and redis.call('GET', KEYS[1]) == ARGV[1] then return 1 end
return 0
`

// Request reads the marker for one request that checks it more than once: the credential
// stamp, the gate, and the page after its snapshot. Every check is a Cache read, so an absent
// marker is reused only from Python's shared entry, for that entry's own lifetime. A marker
// that permits access is never in the shared entry: Request holds it for this request alone,
// for at most the TTL, and only while Redis confirms that no marker writer has run since.
// A writer, an expired answer, a Redis error or the cache off reads Firestore.
type Request struct {
	cache *Cache

	mu         sync.Mutex
	uid        string
	generation string // "" holds nothing
	readAt     time.Time
	fields     map[string]any
}

// Request starts one request's reads. Do not keep it past the request.
func (c *Cache) Request() *Request { return &Request{cache: c} }

// ReadDeletionMarker returns the marker's fields as of this call, nil when absent.
func (r *Request) ReadDeletionMarker(ctx context.Context, uid string) (map[string]any, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.generation != "" && r.uid == uid && r.cache.clock.Now().Sub(r.readAt) < r.cache.ttl && r.cache.confirm(ctx, uid, r.generation) {
		r.cache.results.WithLabelValues("confirmed").Inc()
		return r.fields, nil
	}
	r.generation = ""
	readAt := r.cache.clock.Now()
	fields, generation, err := r.cache.read(ctx, uid)
	if err != nil || fields == nil {
		return fields, err
	}
	r.uid, r.generation, r.fields, r.readAt = uid, generation, fields, readAt
	return fields, nil
}

func (c *Cache) confirm(ctx context.Context, uid, generation string) bool {
	root, ok := rootKey(uid)
	if !ok {
		return false
	}
	reply, err := c.eval(ctx, confirmScript, []string{root + ":generation", root + ":writers"}, generation)
	return err == nil && reply.Int == 1
}

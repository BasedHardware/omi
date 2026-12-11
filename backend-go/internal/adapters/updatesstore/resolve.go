package updatesstore

import (
	"context"
	"errors"
	"sync"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// PointerSource reads a macOS channel pointer and its manifest from the document store,
// which is the only authority for what a channel points at.
type PointerSource interface {
	// Read returns the channel's pointer release. found is false when the channel has no
	// pointer. An error means the pointer could not be read or does not validate.
	// serving is the pointer's stored serving_backends value, passed through to the cache.
	Read(ctx context.Context, call apix.Call, channel rules.Channel) (release rules.PointerRelease, serving any, found bool, err error)
}

// Pointers implements updates.Pointers: the live cache, then the document store, then the
// last-known-good copy. It is safe for concurrent use.
type Pointers struct {
	cache  *PointerCache
	source PointerSource

	mu sync.Mutex
	// floor is the highest generation this process has read from the store for a channel. A
	// cached entry below it was written by a reader that lost a race with a pointer move,
	// so it is read again instead of served. The floor only ever makes this process read
	// the store more often; losing it on restart is safe.
	floor map[rules.Channel]int64
}

// NewPointers returns the resolver.
func NewPointers(cache *PointerCache, source PointerSource) (*Pointers, error) {
	if cache == nil || source == nil {
		return nil, errors.New("updatesstore: a pointer cache and a pointer source are required")
	}
	return &Pointers{cache: cache, source: source, floor: make(map[rules.Channel]int64)}, nil
}

func (p *Pointers) seen(channel rules.Channel) int64 {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.floor[channel]
}

func (p *Pointers) raise(channel rules.Channel, generation int64) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.floor[channel] = max(p.floor[channel], generation)
}

// Resolve implements updates.Pointers.
func (p *Pointers) Resolve(ctx context.Context, call apix.Call, channel rules.Channel) updates.PointerLookup {
	if cached, ok := p.cache.Live(ctx, call, rules.MacOS, channel); ok && rules.AcceptCached(cached.Pointer.Generation, p.seen(channel)) {
		return updates.PointerLookup{Found: true, Release: cached, Source: rules.SourcePointerCache}
	}
	miss := rules.MissAbsent
	release, serving, found, err := p.source.Read(ctx, call, channel)
	switch {
	case err != nil:
		miss = rules.MissInvalid
	case found && rules.AcceptCached(release.Pointer.Generation, p.seen(channel)):
		p.raise(channel, release.Pointer.Generation)
		// A failed cache write is counted by the cache and changes nothing served here.
		if rememberErr := p.cache.Remember(ctx, call, release, serving); rememberErr != nil && call.Err() != nil {
			return updates.PointerLookup{Miss: rules.MissInvalid}
		}
		return updates.PointerLookup{Found: true, Release: release, Source: rules.SourcePointer}
	}
	if lastGood, _, _, ok := p.cache.LastGood(ctx, call, rules.MacOS, channel); ok && rules.AcceptCached(lastGood.Pointer.Generation, p.seen(channel)) {
		return updates.PointerLookup{Found: true, Release: lastGood, Source: rules.SourcePointerLKG}
	}
	return updates.PointerLookup{Miss: miss}
}

// Committed records a pointer move this process has just committed to the store: the live
// and last-known-good copies both name the new release from now on.
func (p *Pointers) Committed(ctx context.Context, call apix.Call, release rules.PointerRelease, serving any) error {
	p.raise(release.Pointer.Channel, release.Pointer.Generation)
	return p.cache.Remember(ctx, call, release, serving)
}

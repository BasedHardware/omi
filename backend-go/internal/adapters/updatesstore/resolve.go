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
	// fields preserves the stored metadata, including absent version and build fields.
	Read(ctx context.Context, call apix.Call, channel rules.Channel) (release rules.PointerRelease, fields map[string]any, found bool, err error)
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
	path := pointerPath(rules.MacOS, channel)
	cached, _, ok, blocked := p.cache.read(ctx, call, path, rules.MacOS, channel)
	if ok && rules.AcceptCached(cached.Pointer.Generation, p.seen(channel)) {
		return updates.PointerLookup{Found: true, Release: cached, Source: rules.SourcePointerCache}
	}
	miss := rules.MissAbsent
	started := p.cache.clock.Now()
	release, fields, found, err := p.source.Read(ctx, call, channel)
	switch {
	case err != nil:
		miss = rules.MissInvalid
	case found && rules.AcceptCached(release.Pointer.Generation, p.seen(channel)):
		p.raise(channel, release.Pointer.Generation)
		if channel == rules.Beta && p.cache.clock.Now().Sub(started) >= rules.PointerLiveTTL {
			return updates.PointerLookup{Miss: rules.MissInvalid}
		}
		return p.publish(ctx, call, release, fields)
	case found && channel == rules.Beta:
		miss = rules.MissInvalid
	}
	lastGood, _, ok, lastBlocked := p.cache.read(ctx, call, path+":lkg", rules.MacOS, channel)
	if blocked || lastBlocked {
		return updates.PointerLookup{Miss: rules.MissInvalid}
	}
	if ok && rules.AcceptCached(lastGood.Pointer.Generation, p.seen(channel)) {
		return updates.PointerLookup{Found: true, Release: lastGood, Source: rules.SourcePointerLKG}
	}
	return updates.PointerLookup{Miss: miss}
}

func (p *Pointers) publish(ctx context.Context, call apix.Call, release rules.PointerRelease, fields map[string]any) updates.PointerLookup {
	newer, err := p.cache.publish(ctx, call, release, fields)
	beta := release.Pointer.Channel == rules.Beta
	if err != nil && (beta || call.Err() != nil) {
		return updates.PointerLookup{Miss: rules.MissInvalid}
	}
	if beta && newer != "" {
		winner, _, ok := decodePointer(newer, rules.MacOS, rules.Beta)
		if !ok || !rules.AcceptCached(winner.Pointer.Generation, p.seen(rules.Beta)) {
			return updates.PointerLookup{Miss: rules.MissInvalid}
		}
		return updates.PointerLookup{Found: true, Release: winner, Source: rules.SourcePointerCache}
	}
	return updates.PointerLookup{Found: true, Release: release, Source: rules.SourcePointer}
}

package syncreceipts

import (
	"context"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Hub is the instance's one Redis connection for receipt wakes. It holds a single
// PSUBSCRIBE on every owner's sync_receipt_ready channel and fans each published job id out
// to the waits of that owner, so a thousand open waits still use one subscription
// connection. While it is not subscribed, a new wait is the transport fallback; when its
// connection ends, every open wait is, because a wake may have been lost.
type Hub struct {
	redis  *redisx.Client
	prefix string
	clock  clock.Clock

	mu    sync.Mutex
	up    bool
	waits map[string]map[*hubWait]struct{}
}

type hubWait struct {
	ids  []string
	woke chan string
	down chan struct{}
}

// NewHub returns the hub for the stage's channels (Python's sync_stage.redis_key); Run
// must be running for it to subscribe.
func NewHub(redis *redisx.Client, stage string, c clock.Clock) *Hub {
	return &Hub{redis: redis, prefix: Waiter{Stage: stage}.key("sync_receipt_ready:"), clock: c, waits: map[string]map[*hubWait]struct{}{}}
}

// Waiting reports the number of active waits across all owners.
func (h *Hub) Waiting() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	total := 0
	for _, waits := range h.waits {
		total += len(waits)
	}
	return total
}

// Subscribed reports whether the hub holds its subscription now.
func (h *Hub) Subscribed() bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.up
}

// Run holds the subscription until ctx ends, resubscribing a second after a failure.
func (h *Hub) Run(ctx context.Context) {
	for {
		if sub, err := h.redis.PSubscribe(ctx, h.prefix+"*"); err == nil {
			h.serve(ctx, sub)
		}
		select {
		case <-ctx.Done():
			return
		case <-h.clock.After(time.Second):
		}
	}
}

func (h *Hub) serve(ctx context.Context, sub *redisx.Subscription) {
	defer sub.Close()
	h.mu.Lock()
	h.up = true
	h.mu.Unlock()
	defer h.lost()
	for {
		select {
		case m := <-sub.Messages():
			h.deliver(m)
		case <-sub.Done():
			return
		case <-ctx.Done():
			return
		}
	}
}

// lost ends every open wait with the transport fallback.
func (h *Hub) lost() {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.up = false
	for _, waits := range h.waits {
		for w := range waits {
			close(w.down)
		}
	}
	clear(h.waits)
}

func (h *Hub) deliver(m redisx.Message) {
	owner, ok := strings.CutPrefix(m.Channel, h.prefix)
	if !ok {
		return
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	for w := range h.waits[owner] {
		if slices.Contains(w.ids, m.Payload) {
			select {
			case w.woke <- m.Payload:
			default:
			}
		}
	}
}

// watch registers a wait for the owner's jobs; ok is false while the hub is not subscribed.
// A wake published after watch returns reaches it, or it receives down.
func (h *Hub) watch(owner string, ids []string) (w *hubWait, ok bool) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if !h.up {
		return nil, false
	}
	w = &hubWait{ids: ids, woke: make(chan string, 1), down: make(chan struct{})}
	if h.waits[owner] == nil {
		h.waits[owner] = map[*hubWait]struct{}{}
	}
	h.waits[owner][w] = struct{}{}
	return w, true
}

func (h *Hub) leave(owner string, w *hubWait) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if waits := h.waits[owner]; waits != nil {
		delete(waits, w)
		if len(waits) == 0 {
			delete(h.waits, owner)
		}
	}
}

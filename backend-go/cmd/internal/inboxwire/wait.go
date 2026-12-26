package inboxwire

import (
	"context"
	"crypto/sha256"
	"fmt"
	"slices"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpoauthstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	gate "github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Wake reserves one slot per agent on the dedicated blocking Redis pool.
type Wake struct {
	Redis  *redisx.Client
	Drain  <-chan struct{}
	mu     sync.Mutex
	active map[string]bool
}

func unavailable() *apix.Error {
	return &apix.Error{Status: 503, Detail: "Voice wake temporarily unavailable", Reason: voiceproxy.VoiceStoreUnavailable, Header: map[string]string{"Retry-After": "5"}}
}

// Wait returns wake notices only while the original key can still read the inbox.
func (w *Wake) Wait(ctx context.Context, c apix.Call, after string, d time.Duration) (string, []string, error) {
	r, ok := ctx.Value(scopeKey{}).(*request)
	if !ok || r.identity.Key.ID == "" || r.identity.Principal.Tenant != c.Tenant() {
		return "", nil, mcprest.AuthUnavailable()
	}
	key := fmt.Sprintf("chat:voice-inbox:%x", sha256.Sum256([]byte(c.Tenant()+":"+r.identity.Key.ID)))
	w.mu.Lock()
	if w.active[key] || len(w.active) >= 4 {
		w.mu.Unlock()
		return "", nil, unavailable()
	}
	if w.active == nil {
		w.active = make(map[string]bool)
	}
	w.active[key] = true
	w.mu.Unlock()
	defer func() { w.mu.Lock(); delete(w.active, key); w.mu.Unlock() }()
	deadline := time.Now().Add(d)
	ctx, cancel := context.WithDeadline(ctx, deadline.Add(2*time.Second))
	defer cancel()
	go func() {
		select {
		case <-w.Drain:
			cancel()
		case <-ctx.Done():
		}
	}()
	if err := c.Err(); err != nil {
		return "", nil, err
	}
	next, ids, err := ReadStream(ctx, w.Redis, key, after, deadline)
	if err != nil {
		return "", nil, unavailable()
	}
	if len(ids) > 0 {
		if err = r.recheck(ctx); err != nil {
			return "", nil, err
		}
	}
	return next, ids, nil
}

func (r *request) recheck(ctx context.Context) error {
	store := mcpoauthstore.Store{
		List: func(root, field, value string) ([]map[string]any, error) {
			return r.docs.LookupMCPCredential(ctx, root, field, value)
		},
		Get: func(key string) (string, bool, error) { return r.redis.Get(ctx, key) },
	}
	id, err := store.IdentifyKeyHash(r.identity.Key.Hash)
	if err != nil {
		return mcprest.AuthUnavailable()
	}
	if id.UID == "" {
		return mcprest.UnknownKey()
	}
	if id.UID != r.identity.Principal.Tenant || id.App != r.identity.Key.App || id.Key != r.identity.Key.ID || !slices.Contains(id.Scopes, "chat.read") {
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Voice inbox access is no longer available"}
	}
	fields, err := r.docs.ReadDeletionMarker(ctx, id.UID)
	if err != nil {
		return mcprest.AuthUnavailable()
	}
	if decision := gate.Gate(fields != nil, fields["wipe_status"]); decision.Blocked {
		return &apix.Error{Status: 403, Reason: apix.ReasonAccountDeleting, Detail: map[string]any{"code": decision.Code, "status": decision.Status, "retryable": false}}
	}
	return nil
}

package conversationwritestore

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Hints updates the Python-compatible Redis keys after Firestore commits.
type Hints struct {
	Redis *redisx.Client
	Log   *slog.Logger
}

// Visibility refreshes the shared link lookup and public membership.
func (h Hints) Visibility(ctx context.Context, call apix.Call, id, value string) {
	const public = "public-memories"
	if call.Err() != nil {
		return
	}
	key := "memories-visibility:" + id
	if value == "private" {
		_, delErr := h.Redis.Del(ctx, key)
		_, setErr := h.Redis.Do(ctx, "SREM", public, id)
		h.report(ctx, errors.Join(delErr, setErr))
		return
	}
	keyErr := h.Redis.SetEX(ctx, key, call.Tenant(), 24*time.Hour)
	_, setErr := h.Redis.Do(ctx, "SADD", public, id)
	h.report(ctx, errors.Join(keyErr, setErr))
}

// PeopleStats advances the cache generation used by readers.
func (h Hints) PeopleStats(ctx context.Context, call apix.Call) {
	if call.Err() != nil {
		return
	}
	id, err := uuid.NewRandom()
	if err != nil {
		h.report(ctx, err)
		return
	}
	ctx, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
	defer cancel()
	h.report(ctx, h.Redis.SetEX(ctx, "people_stats:v1:"+call.Tenant()+":generation",
		strings.ReplaceAll(id.String(), "-", ""), 24*time.Hour))
}

func (h Hints) report(ctx context.Context, err error) {
	if err != nil && h.Log != nil {
		h.Log.WarnContext(ctx, "conversation write cache hint failed")
	}
}

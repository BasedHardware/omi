// Package desktopstore implements the desktop unit's Redis readiness port.
package desktopstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// RedisReadiness probes Redis with a client owned by the process.
type RedisReadiness struct {
	client *redisx.Client
}

var _ desktop.RedisReadiness = (*RedisReadiness)(nil)

// NewRedisReadiness adapts an existing client. Its owner closes it on shutdown.
func NewRedisReadiness(client *redisx.Client) (*RedisReadiness, error) {
	if client == nil {
		return nil, errors.New("desktopstore: readiness requires a Redis client")
	}
	return &RedisReadiness{client: client}, nil
}

// Ping runs one Redis PING for a live request and classifies its result.
func (r *RedisReadiness) Ping(ctx context.Context, call apix.Call) rules.ProbeResult {
	if call.Err() != nil {
		return rules.ProbeTransport
	}
	reply, err := r.client.Do(ctx, "PING")
	if err != nil {
		return classify(err)
	}
	if reply.Str != "PONG" {
		return rules.ProbeUnexpected
	}
	return rules.ProbeReady
}

func classify(err error) rules.ProbeResult {
	callErr, ok := errors.AsType[*redisx.CallError](err)
	if !ok || callErr.Kind != redisx.KindRejected {
		return rules.ProbeTransport
	}
	switch callErr.Code {
	case "AUTH", "NOAUTH", "WRONGPASS":
		return rules.ProbeAuth
	case "LOADING":
		return rules.ProbeTransport
	default:
		return rules.ProbeCommand
	}
}

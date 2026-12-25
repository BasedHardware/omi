package mcpoauth

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type batchCaller struct{ apix.Call }

func (batchCaller) Tenant() string { return "uid" }

type batchLimiter struct {
	HostedProduct
	slots int
}

func (l *batchLimiter) Take(_ context.Context, _ apix.RateLimit, _ string) (apix.Count, error) {
	l.slots++
	if l.slots == 1 {
		return apix.Count{}, errors.New("limiter unavailable")
	}
	return apix.Count{Current: 2, Max: 1, TTLSeconds: 1}, nil
}

func TestMCPBatchLimiterOutage(t *testing.T) {
	for _, path := range []string{"/v1/mcp", "/v1/mcp/sse"} {
		limit := mcpLimit("POST", path)
		if limit.Name != "mcp:sse" || limit.Outage != apix.OutageAllow {
			t.Fatal(limit)
		}
	}
	p := Ports{hosted: &batchLimiter{}}
	if err := p.admitBatch(t.Context(), batchCaller{}, 2); err != nil {
		t.Fatal(err)
	}
	l := &batchLimiter{}
	p.hosted = l
	if err := p.admitBatch(t.Context(), batchCaller{}, 3); err == nil || l.slots != 2 {
		t.Fatal("missed live limit after transient outage")
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	p.hosted = &batchLimiter{}
	if err := p.admitBatch(ctx, batchCaller{}, 2); err == nil {
		t.Fatal("admitted canceled request")
	}
}

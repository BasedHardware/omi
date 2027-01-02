package desktop

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/desktop/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// RedisReadiness probes the instance with one tenant-independent PING.
type RedisReadiness interface {
	Ping(context.Context, apix.Call) rules.ProbeResult
}

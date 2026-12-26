package supportadminstore

import (
	"context"
	"net"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// CaseLimit reproduces endpoints.rate_limit_custom's per-process FIFO and wire refusal.
type CaseLimit struct{ Clock clock.Clock }

// Name identifies this fence at mount.
func (CaseLimit) Name() string { return "fair_use_case_status" }

// For allocates one window per socket peer on the public case route only.
func (f CaseLimit) For(_, pattern string, policy apix.Policy) (apix.Admit, error) {
	if pattern != "/v1/fair-use/case/{case_ref}/status" {
		var skip apix.Admit
		return skip, nil
	}
	windows := make(map[string]rules.Window)
	var order []string
	var mu sync.Mutex
	return func(_ context.Context, p apix.Principal, in apix.Input) (apix.Principal, *apix.Error) {
		host, _, err := net.SplitHostPort(in.RemoteAddr)
		if err != nil {
			host = in.RemoteAddr
		}
		mu.Lock()
		defer mu.Unlock()
		w, exists := windows[host]
		next, current, _ := w.Hit(f.Clock.Now().Unix(), int64(policy.RateLimit.Window/time.Second))
		if current > int64(policy.RateLimit.Max) {
			return p, authError(429, apix.ReasonRateLimited, "Too Many Requests")
		}
		if !exists {
			order = append(order, host)
			if len(order) > 100000 {
				delete(windows, order[0])
				order = order[1:]
			}
		}
		windows[host] = next
		return p, nil
	}, nil
}

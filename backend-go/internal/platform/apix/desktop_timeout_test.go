package apix

import (
	"testing"
	"time"
)

func TestInstallerDeadlineOnlyForBreakglass(t *testing.T) {
	s := Server{cfg: Config{Timeouts: DefaultTimeouts()}}
	r := Route{Method: "POST", Pattern: "/v2/desktop/beta/breakglass", Policy: Policy{Timeout: TimeoutDefault}}
	if got := s.routeTimeout(r); got != 25*time.Minute {
		t.Errorf("installer budget %s", got)
	}
	r.Pattern = "/v2/desktop/beta/promote-candidate"
	if got := s.routeTimeout(r); got != s.cfg.Timeouts[TimeoutDefault] {
		t.Errorf("ordinary candidate budget %s", got)
	}
}

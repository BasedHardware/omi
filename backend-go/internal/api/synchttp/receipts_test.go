package synchttp

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type pollCounter struct {
	unused
	polls *int
}

func (p pollCounter) Poll(context.Context, apix.Call) (bool, error) { *p.polls++; return true, nil }

type allowGate map[string]bool

func (g allowGate) Enabled(_ context.Context, c apix.Call, key string) bool {
	return key == ReceiptLongPoll && g[c.Tenant()]
}

// The focused unit serves receipts/wait alone. receipt_long_poll decides per account, before
// the poll counter is charged, and an account it is off for gets the unknown-route 404.
func TestReceiptsWaitUnitGatesPerAccount(t *testing.T) {
	if _, err := ReceiptsWaitUnit(Ports{Store: unused{}, Cache: unused{}, Processor: unused{}, Receipts: unused{}}); err == nil {
		t.Fatal("built without a per-account gate")
	}
	polls := 0
	waiter := waitStub{ready: []string{"bp_a"}}
	u, err := ReceiptsWaitUnit(Ports{Store: waiter, Cache: pollCounter{polls: &polls}, Processor: waiter, Receipts: waiter, Gate: allowGate{"acct-enabled-1": true}})
	if err != nil {
		t.Fatal(err)
	}
	if u.Name != ReceiptsWaitName || len(u.Routes) != 1 || u.Routes[0].Method != http.MethodPost || u.Routes[0].Pattern != wait ||
		u.Routes[0].Policy.Effect != apix.EffectReadWithCache || u.Routes[0].Policy.RateLimit.Subject != apix.SubjectCustom {
		t.Fatalf("unit %+v", u)
	}
	if d := ReceiptsWaitDeclaration(); len(d.Routes) != 1 || d.Routes[0].Handle != nil || d.Routes[0].Policy.Effect != apix.EffectReadWithCache {
		t.Fatalf("declaration %+v", d)
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct {
		uid, body, want string
		status, polls   int
	}{
		{"acct-disabled-1", `{"job_ids":["bp_a"]}`, "Not Found", 404, 0},
		{"acct-disabled-1", `{"job_ids":[]}`, "", 422, 0},
		{"acct-enabled-1", `{"job_ids":["bp_a"]}`, `"receipts":[{"job_id":"bp_a"`, 200, 1},
	} {
		polls = 0
		req := httptest.NewRequestWithContext(t.Context(), "POST", wait, strings.NewReader(tc.body))
		req.Header.Set("Authorization", apitest.Bearer(tc.uid))
		req.Header.Set("X-App-Version", "1.0.601")
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != tc.status || !strings.Contains(w.Body.String(), tc.want) || polls != tc.polls {
			t.Errorf("%s %s: %d %s polls=%d", tc.uid, tc.body, w.Code, w.Body.String(), polls)
		}
	}
}

type brokenCounter struct{ unused }

func (brokenCounter) Poll(context.Context, apix.Call) (bool, error) {
	return false, errors.New("redis down")
}

// Each degraded answer is counted once: a Redis-less waiter and a failed poll counter.
func TestReceiptWaitCountsDegradedAnswers(t *testing.T) {
	c := apitest.CallForTest(t, "owner")
	counted := map[string]int{}
	p := Ports{Store: waitStub{}, Processor: waitStub{}, Receipts: waitStub{err: ErrTransportDown}, Cache: brokenCounter{},
		Fallback: func(reason string) { counted[reason]++ }}
	if o := p.throttle(t.Context(), c, "x", true); o.Status != 0 {
		t.Fatalf("failed counter refused: %+v", o)
	}
	if o := p.collect(t.Context(), c, []string{"bp_a"}, false); o.Status != 200 {
		t.Fatalf("transport down: %+v", o)
	}
	if counted[FallbackLimiter] != 1 || counted[FallbackTransport] != 1 || len(counted) != 2 {
		t.Fatalf("counted %v", counted)
	}
}

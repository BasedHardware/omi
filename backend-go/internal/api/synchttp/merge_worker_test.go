package synchttp

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type mergeSpy struct{ jobs []Task }

func (m *mergeSpy) Merge(_ context.Context, _ apix.Call, task Task) (int, Outcome) {
	m.jobs = append(m.jobs, task)
	return 409, Outcome{State: "account_pending_deletion"}
}

func TestDarkMergeUnit(t *testing.T) {
	spy := &mergeSpy{}
	unit, err := AudioMergeUnit(spy)
	if err != nil || len(unit.Routes) != 1 {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	const payload = `{"uid":"u","conversation_id":"c","schema_version":2}`
	for _, tc := range []struct {
		body, token string
		want        int
	}{
		{payload, "", 403}, {payload, "bad", 403}, {"{}", apitest.TestOIDCIdentity, 200}, {payload, apitest.TestOIDCIdentity, 409},
	} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, merge, strings.NewReader(tc.body))
		req.Header.Set("X-CloudTasks-TaskRetryCount", "3")
		if tc.token != "" {
			req.Header.Set("Authorization", "Bearer "+tc.token)
		}
		out := httptest.NewRecorder()
		kit.Handler().ServeHTTP(out, req)
		if out.Code != tc.want {
			t.Errorf("got %d %s want %d", out.Code, out.Body, tc.want)
		}
	}
	if len(spy.jobs) != 1 || spy.jobs[0].Retry != 3 || spy.jobs[0].UID != "u" {
		t.Fatal(spy.jobs)
	}
}

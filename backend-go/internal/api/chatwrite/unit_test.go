package chatwrite

import (
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestRoutes(t *testing.T) {
	u := Unit(Ports{})
	apitest.CheckPolicies(t, u)
	if len(u.Routes) != 15 {
		t.Fatal(len(u.Routes))
	}
	for _, r := range u.Routes {
		if r.Policy.Effect != apix.EffectMutation || r.Policy.Deletion != apix.GateEnforced || r.Policy.DataDomain != apix.DomainChat {
			t.Fatal(r.Pattern)
		}
	}
	if _, err := apitest.Mount(u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}); err != nil {
		t.Fatal(err)
	}
}

func TestValidation(t *testing.T) {
	h := apitest.Handler(Unit(Ports{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct {
		method, path, body string
		status             int
	}{
		{"POST", "/v2/messages/share", "{}", 400},
		{"POST", "/v2/messages/share", `{"message_ids":[null]}`, 422},
		{"POST", "/v2/messages/share", `{"message_ids":true}`, 422},
		{"POST", "/v2/messages/device-tool/a/result", `{"result":[]}`, 422},
		{"POST", "/v2/messages/device-tool/a/result", `{}`, 422},
		{"POST", "/v2/messages/device-tool/a/result", `{"result":{"x":"` + strings.Repeat("é", 11000) + `"}}`, 413},
		{"POST", "/v2/messages/device-tool/" + strings.Repeat("x", 101) + "/result", `{"result":{}}`, 400},
		{"PATCH", "/v2/messages/m/rating", `{"reason":"bad"}`, 422},
		{"PATCH", "/v2/messages/m/rating", `{"rating":"NaN"}`, 422},
		{"PATCH", "/v2/messages/m/rating", `{"comment":"` + strings.Repeat("∂", 1001) + `"}`, 422},
		{"PATCH", "/v2/chat-sessions/s", `{"starred":[]}`, 422},
		{"POST", "/v2/chat-sessions", `{"title":"` + strings.Repeat("a", 501) + `"}`, 422},
		{"POST", "/v2/chat-sessions", `{`, 422},
		{"POST", "/v1/files", "", 422}, {"POST", "/v2/files", "", 422},
		{"POST", "/v2/voice-message/transcribe?channels=3", "audio", 400},
	} {
		t.Run(tc.path, func(t *testing.T) {
			req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
			req.Header.Set("Authorization", apitest.Bearer("owner"))
			req.Header.Set("Content-Type", "application/octet-stream")
			w := httptest.NewRecorder()
			h.ServeHTTP(w, req)
			if w.Code != tc.status || !strings.Contains(w.Body.String(), "detail") {
				t.Fatal(w.Code, w.Body.String())
			}
		})
	}
}

func TestOperationScope(t *testing.T) {
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}, IdempotencyKey: "a"})
	if uuid(call.Operation("session")) == uuid(call.Operation("upload:0")) {
		t.Fatal("operation collision")
	}
}

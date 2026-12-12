package apix_test

import (
	"context"
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type audienceVerifier struct {
	calls int
}

func (v *audienceVerifier) Authenticate(_ context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	v.calls++
	if class != apix.AuthFirebaseUser {
		return apix.Principal{}, &apix.Error{Status: http.StatusInternalServerError}
	}
	switch in.Header("Authorization") {
	case "Bearer accepted":
		return apix.Principal{Tenant: testUID}, nil
	case "Bearer unavailable":
		return apix.Principal{}, &apix.Error{Status: http.StatusServiceUnavailable, Reason: apix.ReasonAuthUnavailable}
	default:
		return apix.Principal{}, &apix.Error{Status: http.StatusUnauthorized, Reason: apix.ReasonUnauthenticated}
	}
}

func TestOptionalFirebaseAudience(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, header, uid string
		needed, deleting  bool
		calls             int
	}{
		{name: "anonymous", needed: true},
		{name: "verified", header: "Bearer accepted", uid: testUID, needed: true, calls: 1},
		{name: "deleting", header: "Bearer accepted", uid: testUID, needed: true, deleting: true, calls: 1},
		{name: "invalid", header: "Bearer rejected", needed: true, calls: 1},
		{name: "outage", header: "Bearer unavailable", needed: true, calls: 1},
		{name: "no candidate needs UID", header: "Bearer accepted"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			policy := publicPolicy()
			policy.OptionalFirebaseAudience = true
			handle := func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
				if tc.needed {
					if a, b := call.AudienceUID(), call.AudienceUID(); a != tc.uid || b != tc.uid {
						t.Errorf("audience UID = %q, %q, want %q", a, b, tc.uid)
					}
				}
				if call.Tenant() != "" || call.Principal().Tenant != "" || call.Principal().Class != apix.AuthNone {
					t.Errorf("unexpected principal: %+v", call.Principal())
				}
				return apix.Output{}, nil
			}
			verifier := &audienceVerifier{}
			b := newBench(t, unitOf(route("GET", "/v2/firmware/latest", policy, handle)), withAuth(apix.AuthFirebaseUser, verifier))
			if tc.deleting {
				b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
			}
			res := b.do(t, request{method: "GET", path: "/v2/firmware/latest", headers: map[string]string{"Authorization": tc.header}})
			if res.Code != http.StatusOK || verifier.calls != tc.calls || b.gate.reads != 0 {
				t.Errorf("status = %d, verifier calls = %d, gate reads = %d", res.Code, verifier.calls, b.gate.reads)
			}
		})
	}
}

func TestMandatoryFirebaseOutageStillRefuses(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	b := newBench(t, unitOf(route("GET", "/v1/things", policy, echo)), withAuth(apix.AuthFirebaseUser, &audienceVerifier{}))
	res := b.do(t, request{method: "GET", path: "/v1/things", headers: map[string]string{"Authorization": "Bearer unavailable"}})
	if res.Code != http.StatusServiceUnavailable {
		t.Errorf("status = %d, want 503", res.Code)
	}
}

func TestOptionalFirebaseAudienceMustStandAlone(t *testing.T) {
	t.Parallel()
	policy := publicPolicy()
	policy.OptionalFirebaseAudience = true
	policy.Auth = []apix.AuthClass{apix.AuthAdminKey}
	wantOneProblem(t, mountProblems(t, unitOf(route("GET", "/v2/firmware/latest", policy, echo))), "OptionalFirebaseAudience requires AuthNone")
}

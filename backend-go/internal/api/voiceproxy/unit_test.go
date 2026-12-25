package voiceproxy_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

type noEffects struct{ t *testing.T }

func (n noEffects) Get(context.Context, apix.Call) (string, error) {
	n.t.Error("unexpected voice read")
	return "", nil
}

func (n noEffects) Set(context.Context, apix.Call, string) (string, error) {
	n.t.Error("unexpected voice write")
	return "", nil
}

func (n noEffects) Live(context.Context, apix.Call) ([]voiceproxy.Release, error) {
	n.t.Error("unexpected release read")
	return nil, nil
}

func (n noEffects) Current(context.Context, apix.Call) (voiceproxy.Pick, error) {
	n.t.Error("unexpected model access")
	return voiceproxy.Pick{}, nil
}

func TestSliceOneRoutePoliciesAndMountGate(t *testing.T) {
	t.Parallel()
	noIO := noEffects{t}
	ports := voiceproxy.Ports{Voices: noIO, Releases: noIO}
	unit, err := voiceproxy.Unit(ports)
	if err != nil || len(unit.Routes) != 6 {
		t.Fatalf("disabled mount: %d routes, %v", len(unit.Routes), err)
	}
	handler := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	refused := []struct{ method, path string }{
		{"GET", "/v1/auto/model-pick"},
		{"POST", "/v1/stt/transcribe"},
		{"POST", "/v2/tts/synthesize"},
		{"POST", "/v1/tts/synthesize"},
		{"POST", "/updates/releases"},
		{"PATCH", "/updates/releases/promote"},
	}
	for _, r := range refused {
		q := httptest.NewRequestWithContext(t.Context(), r.method, r.path, nil)
		q.Header.Set("Authorization", apitest.Bearer("uid-test-user"))
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, q)
		if w.Code != 404 {
			t.Errorf("%s %s = %d, want 404", r.method, r.path, w.Code)
		}
	}
	ports.Models = noIO
	unit, err = voiceproxy.Unit(ports)
	if err != nil || len(unit.Routes) != 6 {
		t.Fatalf("unapproved model port: %d routes, %v", len(unit.Routes), err)
	}
	ports.ApprovalA = true
	unit, err = voiceproxy.Unit(ports)
	if err != nil || len(unit.Routes) != 7 {
		t.Fatalf("enabled mount: %d routes, %v", len(unit.Routes), err)
	}
	effects := map[string]apix.Effect{
		"GET /v1/tts/voices":      apix.EffectPureRead,
		"GET /v1/users/voice":     apix.EffectPureRead,
		"PATCH /v1/users/voice":   apix.EffectMutation,
		"GET /v1/auto/model-pick": apix.EffectReadWithCache,
		"GET /appcast.xml":        apix.EffectReadWithCache,
		"GET /updates/latest":     apix.EffectReadWithCache,
		"GET /download":           apix.EffectReadWithCache,
	}
	for _, r := range unit.Routes {
		key := r.Method + " " + r.Pattern
		if want, ok := effects[key]; !ok || r.Policy.Effect != want {
			t.Errorf("%s effect = %v, want %v", key, r.Policy.Effect, want)
		}
		delete(effects, key)
		if r.Policy.RateLimit != apix.NoRateLimit() {
			t.Errorf("%s %s has a limiter", r.Method, r.Pattern)
		}
		switch r.Pattern {
		case "/appcast.xml", "/updates/latest", "/download":
			if len(r.Policy.Auth) != 1 || r.Policy.Auth[0] != apix.AuthNone || r.Policy.Deletion != apix.GateNone {
				t.Errorf("public policy = %+v", r.Policy)
			}
		default:
			if len(r.Policy.Auth) != 2 || r.Policy.Auth[0] != apix.AuthFirebaseUser ||
				r.Policy.Auth[1] != apix.AuthAdminKeyUID || r.Policy.Deletion != apix.GateEnforced {
				t.Errorf("UID policy = %+v", r.Policy)
			}
		}
	}
}

func TestVoicePatchMalformedJSONAndBlankModelUID(t *testing.T) {
	t.Parallel()
	noIO := noEffects{t}
	unit, err := voiceproxy.Unit(voiceproxy.Ports{Voices: noIO, Releases: noIO, Models: noIO, ApprovalA: true})
	if err != nil {
		t.Fatal(err)
	}
	handler := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	w := httptest.NewRecorder()
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPatch, "/v1/users/voice", strings.NewReader(`{"voice_id":`))
	r.Header.Set("Authorization", apitest.Bearer("uid-test-user"))
	r.Header.Set("Content-Type", "application/json")
	handler.ServeHTTP(w, r)
	if w.Code != 422 || !strings.Contains(w.Body.String(), `"type":"json_invalid"`) {
		t.Errorf("malformed JSON = %d %s", w.Code, w.Body)
	}
	for _, route := range unit.Routes {
		if route.Pattern != "/v1/auto/model-pick" {
			continue
		}
		call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: " \t\x1c "}})
		_, err := route.Handle(t.Context(), call, apix.Input{})
		refused, ok := errors.AsType[*apix.Error](err)
		if !ok || refused.Status != 401 || refused.Detail != "Unauthorized" {
			t.Fatalf("blank UID = %v", err)
		}
	}
}

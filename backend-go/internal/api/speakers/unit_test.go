package speakers

import (
	"context"
	"errors"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type fixturePort struct {
	err      error
	setShown bool
	ids      []string
	writes   int
}

func (f *fixturePort) Status(context.Context, apix.Call) (SpeechStatus, error) {
	return SpeechStatus{}, f.err
}

func (f *fixturePort) MarkShown(_ context.Context, _ apix.Call, _ time.Time, ids []string, set bool) (bool, error) {
	f.ids, f.setShown = ids, set
	f.writes++
	return true, f.err
}

func (f *fixturePort) Dismiss(context.Context, apix.Call, time.Time) error {
	return f.err
}

func (f *fixturePort) IgnoredVoices(context.Context, apix.Call, time.Time, string, string) ([]IgnoredVoice, error) {
	return []IgnoredVoice{}, f.err
}

func (f *fixturePort) Settings(context.Context, apix.Call) (VoiceSettings, error) {
	return VoiceSettings{PromptsEnabled: true, SaveOther: true}, f.err
}

func (f *fixturePort) Pin(context.Context, apix.Call, time.Time, string, bool) (map[string]any, error) {
	return map[string]any{"id": "person"}, f.err
}

func discardEvent(context.Context, apix.Call, string, map[string]any) {}

func TestReviewedRoutePolicies(t *testing.T) {
	f := &fixturePort{}
	unit := Unit(f, f, discardEvent, clock.Fixed{})
	apitest.CheckPolicies(t, unit)
	want := []string{
		"GET /v3/speech-profile/status",
		"POST /v1/speaker-tag-prompts/shown",
		"POST /v1/speaker-tag-prompts/dismiss",
		"GET /v1/speaker-tag-prompts/ignored-voices",
		"GET /v1/users/voice-profile-settings",
		"PATCH /v1/users/people/{person_id}/pinned",
	}
	effects := []apix.Effect{apix.EffectReadWithCache, apix.EffectMutation, apix.EffectMutation, apix.EffectPureRead, apix.EffectPureRead, apix.EffectMutation}
	got := make([]string, 0, len(unit.Routes))
	for i, route := range unit.Routes {
		if i >= len(effects) || route.Policy.Effect != effects[i] {
			t.Errorf("%s unexpected effect %v", route.Pattern, route.Policy.Effect)
		}
		got = append(got, route.Method+" "+route.Pattern)
		if route.Policy.Deletion != apix.GateEnforced {
			t.Errorf("%s deletion policy = %s", route.Pattern, route.Policy.Deletion)
		}
	}
	if !slices.Equal(got, want) {
		t.Fatalf("routes = %v, want %v", got, want)
	}
}

func TestShownEventAfterStore(t *testing.T) {
	for _, tc := range []struct {
		name, body     string
		storeError     error
		wantStatus     int
		wantSet, event bool
		wantBody       string
	}{
		{name: "default set shown", body: `{"prompt_ids":["issued","issued"]}`, wantStatus: 200, wantSet: true, event: true, wantBody: `{"first_time":true}`},
		{name: "binding only", body: `{"prompt_ids":["issued","issued"],"set_shown":false}`, wantStatus: 200, wantBody: `{"first_time":false}`},
		{name: "store error", body: `{"prompt_ids":["issued","issued"]}`, storeError: errors.New("store unavailable"), wantStatus: 500, wantSet: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := &fixturePort{err: tc.storeError}
			var events int
			emit := func(_ context.Context, _ apix.Call, name string, props map[string]any) {
				events++
				if f.writes != 1 || name != "Speaker Tag Prompts Shown" || props["prompt_count"] != 2 || props["first_time"] != true || len(props) != 2 {
					t.Errorf("event %q %v after %d store calls", name, props, f.writes)
				}
			}
			kit := apitest.Open(t, Unit(f, f, emit, clock.Fixed{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
			resp := unitRequest(t, kit, "POST", "/v1/speaker-tag-prompts/shown", tc.body)
			if resp.Code != tc.wantStatus || f.setShown != tc.wantSet || (events == 1) != tc.event ||
				!slices.Equal(f.ids, []string{"issued", "issued"}) {
				t.Fatalf("response = %d %s, set = %v, ids = %v, events = %d", resp.Code, resp.Body, f.setShown, f.ids, events)
			}
			if tc.wantBody != "" && resp.Body.String() != tc.wantBody {
				t.Errorf("body = %s, want %s", resp.Body, tc.wantBody)
			}
		})
	}
}

func unitRequest(t *testing.T, kit *apitest.Kit, method, path, body string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	req.Header.Set("Authorization", apitest.Bearer("uid-test-speakers"))
	req.Header.Set("Content-Type", "application/json")
	out := httptest.NewRecorder()
	kit.Handler().ServeHTTP(out, req)
	return out
}

func TestRequestValidation(t *testing.T) {
	f := &fixturePort{}
	kit := apitest.Open(t, Unit(f, f, discardEvent, clock.Fixed{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct{ method, path, body, want string }{
		{"POST", "/v1/speaker-tag-prompts/shown", "", "missing"},
		{"POST", "/v1/speaker-tag-prompts/shown", "{", "json_invalid"},
		{"POST", "/v1/speaker-tag-prompts/shown", "null", "missing"},
		{"POST", "/v1/speaker-tag-prompts/shown", `{"set_shown":0.5}`, "bool_type"},
		{"POST", "/v1/speaker-tag-prompts/shown", "[]", "model_attributes_type"},
		{"POST", "/v1/speaker-tag-prompts/shown", `{"prompt_ids":null}`, "list_type"},
		{"POST", "/v1/speaker-tag-prompts/shown", `{"prompt_ids":[null]}`, "string_type"},
		{"POST", "/v1/speaker-tag-prompts/shown", `{"prompt_ids":["a","b","c","d","e","f","g","h","i","j","k"]}`, "List should have at most 10 items after validation, not 11"},
		{"POST", "/v1/speaker-tag-prompts/shown", `{"unexpected":true}`, "extra_forbidden"},
		{"POST", "/v1/speaker-tag-prompts/shown", `{"set_shown":null}`, "bool_type"},
		{"PATCH", "/v1/users/people/person/pinned", "", "missing"},
		{"PATCH", "/v1/users/people/person/pinned?value=maybe", "", "Input should be a valid boolean, unable to interpret input"},
	} {
		resp := unitRequest(t, kit, tc.method, tc.path, tc.body)
		if resp.Code != 422 || !strings.Contains(resp.Body.String(), tc.want) {
			t.Errorf("%s %s %s = %d %s, want 422 %s", tc.method, tc.path, tc.body, resp.Code, resp.Body, tc.want)
		}
	}
	if f.writes != 0 {
		t.Fatal("invalid requests reached the store")
	}
}

func TestMetadataAndProfileErrors(t *testing.T) {
	f := &fixturePort{err: errors.New("dependency unavailable")}
	kit := apitest.Open(t, Unit(f, f, discardEvent, clock.Fixed{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, route := range []struct{ method, path string }{
		{"GET", "/v3/speech-profile/status"}, {"GET", "/v1/speaker-tag-prompts/ignored-voices"},
		{"GET", "/v1/users/voice-profile-settings"}, {"POST", "/v1/speaker-tag-prompts/dismiss"},
		{"PATCH", "/v1/users/people/person/pinned?value=1"},
	} {
		resp := unitRequest(t, kit, route.method, route.path, "")
		if resp.Code != 500 {
			t.Errorf("%s %s = %d %s, want 500", route.method, route.path, resp.Code, resp.Body)
		}
	}
	f.err = ErrPersonMissing
	resp := unitRequest(t, kit, "PATCH", "/v1/users/people/person/pinned?value=yes", "")
	if resp.Code != 404 || resp.Body.String() != `{"detail":"Person not found"}` {
		t.Errorf("missing person = %d %s", resp.Code, resp.Body)
	}
}

package speakerstail

import (
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestDarkManifest(t *testing.T) {
	u := Unit(Ports{})
	apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if len(u.Routes) != 9 {
		t.Fatal(len(u.Routes))
	}
	seen := map[string]bool{}
	for _, k := range []string{"GET /v3/speech-profile/status", "POST /v1/speaker-tag-prompts/shown", "POST /v1/speaker-tag-prompts/dismiss", "GET /v1/speaker-tag-prompts/ignored-voices", "GET /v1/users/voice-profile-settings", "PATCH /v1/users/people/{person_id}/pinned"} {
		seen[k] = true
	}
	for _, r := range u.Routes {
		k := r.Method + " " + r.Pattern
		if seen[k] || strings.HasSuffix(k, "/stream") || r.Policy.Deletion != apix.GateEnforced {
			t.Fatal(k)
		}
		seen[k] = true
	}
}

func TestInvalidInputs(t *testing.T) {
	u := Unit(Ports{})
	for _, tc := range []struct {
		index  int
		body   string
		status int
	}{
		{0, `{"kind":"not_person"}`, 422}, {0, `{"kind":"not_person","person_id":"a/b"}`, 400}, {0, `{"kind":"not_me","segment_ids":[]}`, 422},
		{1, "", 422}, {2, "", 422}, {3, `{"answer":"skip"}`, 422}, {3, `{"kind":"identify","prompt_id":"p","origin":"unnamed","speaker_id":1,"conversation_id":"c","segment_ids":["s"],"answer":"person"}`, 400},
		{3, `{"kind":"owner_check","prompt_id":"p","origin":"auto_user","speaker_id":1,"conversation_id":"c","segment_ids":["s"],"answer":"me"}`, 409},
		{4, "", 422}, {6, `{"source":"unexpected"}`, 422}, {6, `{"extra":true}`, 422},
		{8, `{}`, 422}, {8, `{"voice":{"speaker_id_scope":"s","stream_speaker":"v"},"is_user":true,"person_id":"p"}`, 422},
	} {
		r := u.Routes[tc.index]
		in := apix.Input{Body: []byte(tc.body), Path: func(k string) string {
			return map[string]string{"conversation_id": "c", "speaker_id": "1", "person_id": "__bad__"}[k]
		}, Query: func(string) []string { return []string{"?"} }}
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
		_, err := r.Handle(t.Context(), c, in)
		if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != tc.status {
			t.Errorf("%s %s: %v", r.Pattern, tc.body, err)
		}
	}
}

func TestClipBounds(t *testing.T) {
	for end, want := range map[string]int{"0": 422, "NaN": 422, "+Inf": 422, "12.01": 400, "12": 200} {
		_, e := window(apix.Input{Query: func(k string) []string {
			return []string{map[string]string{"conversation_id": "c", "start": "0", "end": end}[k]}
		}})
		if e == nil && want != 200 || e != nil && e.Status != want {
			t.Errorf("%s: %v", end, e)
		}
	}
}

func TestLegacyIDs(t *testing.T) {
	for _, id := range []string{"__id123__", " a ", "x.y", strings.Repeat("é", 750)} {
		if !validID(id) {
			t.Fatal(id)
		}
	}
	for _, id := range []string{"__a__", "__id__", "..", "a/b", strings.Repeat("é", 751)} {
		if validID(id) {
			t.Fatal(id)
		}
	}
}

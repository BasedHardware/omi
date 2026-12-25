package conversationwrites

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestValidationDetails(t *testing.T) {
	for _, tc := range []struct {
		kind           Kind
		body, fragment string
	}{
		{Summary, "", `"loc":["body"]`},
		{Summary, `{"content":null}`, `"type":"string_type"`},
		{Summary, `{"Content":"x"}`, `"type":"missing"`},
		{Summary, `{"content":""}`, `"min_length":1`},
		{Summary, `{"content":"` + strings.Repeat("語", 10001) + `"}`, `"max_length":10000`},
		{Summary, `{"app_id":1,"content":"ok"}`, `"loc":["body","app_id"]`},
		{Summary, `{"content":`, `"loc":["body",11]`},
		{Events, `{"events_idx":[0],"values":[null]}`, `"type":"bool_type","loc":["body","values",0]`},
		{Events, `{"events_idx":[1.5],"values":[true]}`, `"type":"int_from_float"`},
		{Events, `{"events_idx":null,"values":[]}`, `"type":"list_type"`},
		{Events, `{"events_idx":[],"values":[true]}`, `"ctx":{"error":{}}`},
		{Events, `{"events_idx":[null],"values":["bad"]}`, `"loc":["body","values",0]`},
		{Starred, "", `"input":"bad"`},
		{Visibility, "", `"expected":"'private', 'shared' or 'public'"`},
	} {
		_, err := decode(apix.Input{Path: func(string) string { return "note" }, Body: []byte(tc.body), Query: func(string) []string { return []string{"bad"} }}, tc.kind)
		if err == nil || err.Status != 422 {
			t.Fatalf("%s: expected 422 for %s", tc.kind, tc.fragment)
		}
		detail, e := json.Marshal(err.Detail)
		if e != nil || !strings.Contains(string(detail), tc.fragment) {
			t.Errorf("%s: want %s, got %.200s (%v)", tc.kind, tc.fragment, detail, e)
		}
	}
}

func TestWireCoercions(t *testing.T) {
	in := apix.Input{Path: func(string) string { return "note" }, Body: []byte(`{"events_idx":[" 0 ",1.0,true,"-2.0","1_0"],"values":["N","On",0,1,"f"]}`)}
	edit, err := decode(in, Events)
	if err != nil || !slices.Equal(edit.Indices, []int{0, 1, 1, -2, 10}) || !slices.Equal(edit.Values, []bool{false, true, false, true, false}) {
		t.Fatalf("%+v %v", edit, err)
	}
	in.Body = []byte(`{"app_id":null,"content":"` + strings.Repeat("語", 10000) + `"}`)
	if _, err = decode(in, Summary); err != nil {
		t.Fatal(err)
	}
	for _, value := range []string{"N", "Off", "F", "0", "no", "False"} {
		in.Query = func(string) []string { return []string{"true", value} }
		if edit, err = decode(in, Starred); err != nil || edit.Starred {
			t.Errorf("starred=%s: %+v %v", value, edit, err)
		}
	}
}

type timedStore struct{}

func (timedStore) Apply(_ context.Context, _ apix.Call, edit Edit, render ViewFunc) (Committed, error) {
	fields, err := render.Project(map[string]any{"arrival_at": time.Unix(1, 120000000).In(time.FixedZone("offset", 3600))}, edit.Kind)
	return Committed{Fields: fields, Version: time.Unix(2, 123000)}, err
}

func TestStoredTimingAndRoutePolicy(t *testing.T) {
	f := fixture{}
	p := Ports{Store: timedStore{}, View: f.Render, Heal: f, Hints: f, IndexedEdits: true}
	for _, route := range Unit(p).Routes {
		if route.Method != http.MethodPatch || route.Policy.Effect != apix.EffectMutation ||
			route.Policy.Deletion != apix.GateEnforced || !slices.Equal(route.Policy.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) {
			t.Errorf("unexpected policy for %s", route.Pattern)
		}
	}
	body, err := p.apply(t.Context(), apitest.CallForTest(t, "owner"), Edit{Kind: Title})
	if err != nil {
		t.Fatal(err)
	}
	view, ok := body["conversation"].(map[string]any)
	if !ok || view["updated_at"] != "1970-01-01T00:00:02.000123Z" || view["arrival_at"] != "1970-01-01T00:00:01.120000Z" || view["recorded_start"] != nil {
		t.Fatal(view)
	}
}

func TestMountReadOnlyRejectsAllConversationEdits(t *testing.T) {
	f := fixture{}
	u := Unit(Ports{Store: f, View: f.Render, Heal: f, Hints: f, IndexedEdits: true})
	var server apix.Server
	err := server.MountReadOnly(u, func(string, string) bool { return true })
	var rejected *apix.MountError
	if !errors.As(err, &rejected) || len(rejected.Problems) != 5 {
		t.Fatalf("want five read-only rejections, got %v", err)
	}
	for _, field := range []string{"title", "starred", "visibility", "summary", "events"} {
		want := "PATCH /v1/conversations/{conversation_id}/" + field + ": Policy.Effect"
		if !slices.ContainsFunc(rejected.Problems, func(problem string) bool {
			return strings.HasPrefix(problem, want)
		}) {
			t.Errorf("missing rejection for %s in %v", field, rejected.Problems)
		}
	}
}

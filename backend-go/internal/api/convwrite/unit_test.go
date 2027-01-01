package convwrite

import (
	"context"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

type capture struct{ got Request }

func (w *capture) Execute(_ context.Context, _ apix.Call, r Request) (apix.Output, error) {
	w.got = r
	return apix.Output{}, nil
}

func TestPolicies(t *testing.T) {
	w := new(capture)
	u := Unit(w)
	if len(u.Routes) != 15 {
		t.Fatal(len(u.Routes))
	}
	seen := map[string]bool{}
	for _, route := range u.Routes {
		key := route.Method + " " + route.Pattern
		if seen[key] || route.Policy.Effect != apix.EffectMutation || route.Policy.Deletion != apix.GateEnforced || len(route.Policy.Auth) != 2 {
			t.Fatal(key)
		}
		seen[key] = true
	}
	for _, field := range []string{"title", "starred", "visibility", "summary", "events"} {
		if seen["PATCH "+base+"/"+field] {
			t.Fatalf("conversationwrites owns %s", field)
		}
	}
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	for _, route := range u.Routes {
		if route.Pattern == base+"/calendar-event" && route.Method == http.MethodDelete {
			_, err := route.Handle(ctx, c, apix.Input{Path: func(string) string { return "id" }})
			if err != nil || w.got.Action != "unlink" || w.got.ID != "id" {
				t.Fatal(w.got, err)
			}
			return
		}
	}
	t.Fatal("missing calendar unlink")
}

func TestValidation(t *testing.T) {
	for _, tc := range []struct {
		action, body, value string
		status              int
	}{
		{"text", `{"text":"t","segment_id":""}`, "", 422}, {"text", "{", "", 422}, {"text", `{"segment_id":"a","text":"` + strings.Repeat("字", 10001) + `"}`, "", 422},
		{"tasks", `{"items_idx":[0],"values":["x"]}`, "", 422},
		{"rename", `{"description":"x"}`, "", 422}, {"remove", `{"description":"x"}`, "", 422},
		{"link", `{"event_id":7}`, "", 422}, {"bulk", `{"segment_ids":["s"],"assign_type":"other"}`, "", 400},
		{"speaker", `{"segment_ids":[]}`, "", 422}, {"segment", "", "", 422}, {"merge", `{"conversation_ids":["a"]}`, "", 422},
		{"email", `{"recipient_emails":[]}`, "", 422}, {"delete", "", "bad", 422}, {"reprocess", "", "bad", 422},
	} {
		t.Run(tc.action, func(t *testing.T) {
			in := apix.Input{Path: func(string) string { return "0" }, Body: []byte(tc.body), Query: func(string) []string {
				if tc.value != "" {
					return []string{tc.value}
				}
				return nil
			}}
			_, err := decode(tc.action, tc.body != "", in)
			if err == nil || err.Status != tc.status {
				t.Fatalf("got %v", err)
			}
		})
	}
}

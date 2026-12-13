package userdatawrite

import (
	"fmt"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestRoutes(t *testing.T) {
	seen := map[string]bool{}
	for _, r := range Unit(nil).Routes {
		key := r.Method + " " + r.Pattern
		if seen[key] || r.Policy.Effect != apix.EffectMutation || r.Policy.Deletion != apix.GateEnforced || r.Handle == nil {
			t.Fatal(key)
		}
		seen[key] = true
	}
	if seen["POST /v3/memories"] || len(seen) != 13 {
		t.Fatal(seen)
	}
}

func TestValidation(t *testing.T) {
	for _, tc := range []struct {
		op, body, value string
		status          int
	}{
		{"edit", "", "", 422}, {"edit", `{"value":3}`, "fallback", 422}, {"edit", `{"value":"x","uid":"bad"}`, "", 422},
		{"visibility", `{"value":"friends"}`, "", 400}, {"read", `{"is_read":null}`, "", 422}, {"read", `{"extra":1}`, "", 422},
		{"baseline", "", "bad", 422}, {"review", "", "", 422}, {"clear", "", "everything", 422},
		{"resolve", `{"decision":"unknown"}`, "", 400}, {"resolve", `{"decision":"accept","correction":2}`, "", 422},
		{"revert", `{"operation_id":"abc"}`, "", 422},
		{"create", `{"memories":[{"category":"manual"}]}`, "", 422},
		{"batch", `{"memory_ids":[1]}`, "", 422}, {"batch", `{"memory_ids":[` + strings.Repeat(`"x",`, 100) + `"x"]}`, "", 422},
		{"create", `{"memories":[` + strings.Repeat(`{"content":"x"},`, 100) + `{"content":"y"}]}`, "", 422},
		{"import", `{"source_type":"  "}`, "", 422}, {"import", `{"source_type":"files","items":[{}]}`, "", 422},
	} {
		t.Run(fmt.Sprintf("%s-%d", tc.op, tc.status), func(t *testing.T) {
			_, bad := decode(tc.op, apix.Input{Body: []byte(tc.body), Query: func(string) []string {
				if tc.value == "" {
					return nil
				}
				return []string{tc.value}
			}})
			if bad == nil || bad.Status != tc.status {
				t.Fatalf("got %v", bad)
			}
		})
	}
}

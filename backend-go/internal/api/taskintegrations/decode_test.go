package taskintegrations

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestValidationDetails(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		field         string
		input         any
		kind, message string
	}{
		{"subject_id", "-task", "string_pattern_mismatch", "String should match pattern '^[A-Za-z0-9][A-Za-z0-9._:-]*$'"},
		{"surface", "other", "enum", "Input should be 'suggested' or 'what_matters_now'"},
		{"evidence_refs", make([]any, 51), "too_long", "List should have at most 50 items after validation, not 51"},
		{"expires_at", nil, "datetime_type", "Input should be a valid datetime"},
		{"expires_at", "2026-12-01", "timezone_aware", "Input should have timezone info"},
		{"expires_at", "2026-12-01T12:00:00+24:00", "datetime_from_date_parsing", "Input should be a valid datetime or date, unexpected extra characters at the end of the input"},
	} {
		input := Document{"subject_id": "task", "subject_kind": "task", "surface": "suggested", "dedupe_key": "x", "expires_at": "2026-12-01T12:00:00Z"}
		input[tc.field] = tc.input
		_, issues := Validate(Intervention, input)
		if len(issues) != 1 || issues[0].Type != tc.kind || issues[0].Message != tc.message || len(issues[0].Path) != 1 || issues[0].Path[0] != tc.field {
			t.Errorf("%s: %v", tc.field, issues)
		}
	}
}

func TestBadJSONPositionsCountCharacters(t *testing.T) {
	t.Parallel()
	for _, body := range []string{`{"é":!}`, `"🙂"  !`, `{"é":`} {
		_, err := rawBody([]byte(body))
		if err == nil || err.Status != 422 {
			t.Fatalf("expected JSON rejection: %v", err)
		}
		detail, marshalErr := json.Marshal(err.Detail)
		if marshalErr != nil || !strings.Contains(string(detail), `"loc":["body",5]`) {
			t.Errorf("%s: %s, err=%v", body, detail, marshalErr)
		}
	}
}

// The read capability deliberately has no mutation methods.
type readOnlyStore struct{ PureRead }

func TestOnlySideEffectFreeGETsUseReadCapability(t *testing.T) {
	t.Parallel()
	routes := service{}.readRoutes(readOnlyStore{})
	want := map[string]bool{"/v1/task-integrations": true, "/v1/task-integrations/default": true, "/v1/task-intelligence/debug/evaluations/{evaluation_id}": true}
	for _, route := range routes {
		if route.Method != http.MethodGet || !want[route.Pattern] || route.Policy.MaxBodyBytes != apix.BodyNone {
			t.Fatalf("unexpected read: %s %s", route.Method, route.Pattern)
		}
		delete(want, route.Pattern)
	}
	if len(want) != 0 {
		t.Fatalf("missing reads: %v", want)
	}
}

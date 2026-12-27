package insights

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestAdviceInput(t *testing.T) {
	t.Parallel()
	draft, err := decodeDraft(apix.Input{Body: []byte(`{"content":" Walk ","category":"","confidence":"0.75","unknown":true}`)})
	if err != nil || draft.Content != "Walk" || draft.Category != "other" || draft.Confidence != 0.75 {
		t.Fatalf("draft = %+v, %v", draft, err)
	}
	for _, tc := range []struct {
		body   string
		status int
	}{
		{`{"content":" "}`, 400}, {`{"content":""}`, 422}, {`{"content":"Walk","confidence":null}`, 422},
		{`{"content":"Walk","confidence":1.01}`, 422}, {`{"content":"` + strings.Repeat("🟦", 10001) + `"}`, 422},
	} {
		_, got := decodeDraft(apix.Input{Body: []byte(tc.body)})
		if got == nil || got.Status != tc.status {
			t.Fatalf("expected status %d, got %v", tc.status, got)
		}
	}
	// Pydantic prints a float field's bound as a float (Field(le=1.0)).
	_, over := decodeDraft(apix.Input{Body: []byte(`{"content":"Walk","confidence":1.01}`)})
	wire, marshalErr := json.Marshal(over.Detail)
	if marshalErr != nil || !strings.Contains(string(wire), `"msg":"Input should be less than or equal to 1.0"`) ||
		!strings.Contains(string(wire), `"ctx":{"le":1.0}`) {
		t.Fatalf("confidence bound = %s", wire)
	}
	_, badJSON := decodeDraft(apix.Input{Body: []byte(`{"content":`)})
	if badJSON == nil || badJSON.Status != 422 || badJSON.Reason != apix.ReasonBadJSON {
		t.Fatalf("malformed JSON = %v", badJSON)
	}
	patch, err := decodePatch(apix.Input{Path: func(string) string { return " a1 " }, Body: []byte(`{"is_read":"false"}`)})
	if err != nil || patch.ID != "a1" || patch.IsRead == nil || *patch.IsRead {
		t.Fatalf("patch = %+v, %v", patch, err)
	}
}

func TestReadInput(t *testing.T) {
	t.Parallel()
	in := apix.Input{Query: func(name string) []string {
		return map[string][]string{"limit": {"0", "1000"}, "offset": {"501"}, "include_dismissed": {"yes"}}[name]
	}}
	req, err := decodeAdviceQuery(in)
	if err != nil || req.Limit != 1000 || req.Offset != 501 || !req.IncludeDismissed {
		t.Fatalf("query = %+v, %v", req, err)
	}
	_, err = decodeGraph(in)
	if err == nil || err.Status != 422 {
		t.Fatalf("expected canonical limit error, got %v", err)
	}
	_, err = decodeYear(apix.Input{Path: func(string) string { return "2024" }})
	if err == nil || err.Status != 400 {
		t.Fatalf("expected unsupported year, got %v", err)
	}
}

func TestAdvicePythonWhitespace(t *testing.T) {
	t.Parallel()
	_, err := decodeDraft(apix.Input{Body: []byte(`{"content":" \u001c\u001d "}`)})
	if err == nil || err.Status != 400 {
		t.Fatalf("whitespace content = %v", err)
	}
	id, err := decodeAdviceID(apix.Input{Path: func(string) string { return "\x1e item \x1f" }})
	if err != nil || id != "item" {
		t.Fatalf("trimmed advice ID = %q, %v", id, err)
	}
}

func TestPydanticIntSpellings(t *testing.T) {
	t.Parallel()
	for raw, want := range map[string]int{"1_0.0": 10, "1.": 0, "1__0": 0, "0.1": 0} {
		page, err := decodeGraph(apix.Input{Query: func(key string) []string {
			if key == "limit" {
				return []string{raw}
			}
			return nil
		}})
		if want == 0 && (err == nil || err.Status != 422) || want != 0 && (err != nil || page.Limit != want) {
			t.Fatalf("limit %q = %+v, %v", raw, page, err)
		}
	}
	year, err := decodeYear(apix.Input{Path: func(string) string { return "2_025.00" }})
	if err != nil || year != 2025 {
		t.Fatalf("year = %d, %v", year, err)
	}
}

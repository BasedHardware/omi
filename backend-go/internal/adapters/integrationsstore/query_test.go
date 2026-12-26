package integrationsstore

import (
	"bytes"
	"encoding/json"
	"math"
	"net/url"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestConversationQueryFastAPI(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/queries.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Query  string          `json:"query"`
		Status int             `json:"status"`
		Body   json.RawMessage `json:"body"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		values, err := url.ParseQuery(tc.Query)
		if err != nil {
			t.Fatal(err)
		}
		in := apix.Input{Query: func(k string) []string { return values[k] }}
		limit, issues := queryInt(in, "limit", 100, 1, 1000)
		offset, more := queryInt(in, "offset", 0, 0, math.MaxInt)
		issues = append(issues, more...)
		var discarded bool
		if values.Has("include_discarded") {
			discarded, more = apix.QueryBool(in, "include_discarded")
			issues = append(issues, more...)
		}
		segments, more := queryInt(in, "max_transcript_segments", 100, -1, 1000)
		issues = append(issues, more...)
		status := 200
		got := map[string]any{"limit": limit, "offset": offset, "include_discarded": discarded, "max_transcript_segments": segments}
		if len(issues) > 0 {
			failure := apix.Invalid(issues...)
			status = failure.Status
			got = map[string]any{"detail": failure.Detail}
		}
		data, err := json.Marshal(got)
		if err != nil {
			t.Fatal(err)
		}
		var body map[string]any
		if err = json.Unmarshal(data, &body); err != nil {
			t.Fatal(err)
		}
		canonical, err := json.Marshal(body)
		if err != nil {
			t.Fatal(err)
		}
		if status != tc.Status || !bytes.Equal(canonical, tc.Body) {
			t.Errorf("%q: got %d %s, want %d %s", tc.Query, status, data, tc.Status, tc.Body)
		}
	}
}

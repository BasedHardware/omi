package integrationsstore

import (
	"bytes"
	"encoding/json"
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
		req, failure := decodeConversations(apix.Input{Query: func(k string) []string { return values[k] }, Path: func(string) string { return "app" }})
		q := req.query
		status := 200
		got := map[string]any{"limit": q.Limit, "offset": q.Offset, "include_discarded": q.IncludeDiscarded, "max_transcript_segments": q.maxSegments}
		if failure != nil {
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

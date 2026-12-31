package workstreams

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestSeenSelection(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		body  string
		all   bool
		count int
	}{
		{`{}`, false, 0},
		{`{"ids":["a"],"all":"off"}`, false, 1},
		{`{"all":"YES"}`, true, 0},
		{`{"all":1}`, true, 0},
		{`{"ALL":true,"IDS":["a"]}`, false, 0},
	} {
		got, err := decodeSeen(apix.Input{Body: []byte(tc.body)})
		if err != nil || got.All != tc.all || len(got.IDs) != tc.count {
			t.Errorf("%s: %+v, %v", tc.body, got, err)
		}
	}
	for _, body := range []string{`{"ids":[null]}`, `{"ids":null}`, `{"all":null}`, `{"all":2}`, `{"all":"maybe"}`} {
		if _, err := decodeSeen(apix.Input{Body: []byte(body)}); err == nil || err.Status != 422 {
			t.Errorf("%s: expected 422, got %v", body, err)
		}
	}
}

func TestAttentionCacheControl(t *testing.T) {
	t.Parallel()
	for _, partial := range []bool{true, false} {
		out := attentionResponse(attentionPage{Incomplete: partial, Items: []AttentionItem{}})
		if (out.Header["Cache-Control"] == "no-store") != partial {
			t.Fatal(out.Header)
		}
	}
}

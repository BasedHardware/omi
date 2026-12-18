package integrationsstore_test

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// backend/routers/x_connector.py:list_x_posts returns the rows from
// backend/database/x_posts.py:get_x_posts. Firestore's descending order excludes
// missing dates and breaks ties by descending document ID. Filtering by kind
// instead keeps query order on ties and sorts missing and null dates as "".
func TestXPostsTiedAndAbsentDates(t *testing.T) {
	bench := docstoretest.Open(t)
	store, err := integrationsstore.New(bench.Store, nil)
	if err != nil {
		t.Fatal(err)
	}
	posts := integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}, integrationsstore.Views{}).Posts
	const path = "users/" + owner + "/x_posts/"
	seedDoc(t, bench, path+"a", map[string]any{"id": "a", "kind": "tweet"})
	for _, id := range []string{"b", "c"} {
		seedDoc(t, bench, path+id, map[string]any{"id": id, "kind": "tweet", "created_at": "2026-12-01T00:00:00Z"})
	}
	seedDoc(t, bench, path+"d", map[string]any{"id": "d", "kind": "tweet", "created_at": nil})

	for _, tc := range []struct {
		name  string
		query map[string][]string
		want  string
	}{
		{"unfiltered", nil, `{"posts":[
			{"id":"c","kind":"tweet","created_at":"2026-12-01T00:00:00Z"},
			{"id":"b","kind":"tweet","created_at":"2026-12-01T00:00:00Z"},
			{"id":"d","kind":"tweet","created_at":null}]}`},
		{"filtered", map[string][]string{"kind": {"tweet"}}, `{"posts":[
			{"id":"b","kind":"tweet","created_at":"2026-12-01T00:00:00Z"},
			{"id":"c","kind":"tweet","created_at":"2026-12-01T00:00:00Z"},
			{"id":"a","kind":"tweet"},
			{"id":"d","kind":"tweet","created_at":null}]}`},
		{"limit_inside_tie", map[string][]string{"kind": {"tweet"}, "limit": {"1"}},
			`{"posts":[{"id":"b","kind":"tweet","created_at":"2026-12-01T00:00:00Z"}]}`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
			out, err := posts(t.Context(), call, apix.Input{Query: func(key string) []string { return tc.query[key] }})
			if err != nil {
				t.Fatal(err)
			}
			got, err := json.Marshal(out.Body)
			if err != nil {
				t.Fatal(err)
			}
			assertJSON(t, got, []byte(tc.want))
		})
	}
}

package devtailstore

import (
	"context"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type revokeDuringSearch struct {
	*fixture
	beforeReturn func()
}

func (r revokeDuringSearch) Search(context.Context, apix.Call, string, devtail.Search) (Results, error) {
	r.beforeReturn()
	return r.results, nil
}

func TestGrantRevokedDuringSearch(t *testing.T) {
	f := openFixture(t)
	id := f.memoryKey(t)
	d := f.request(t, create, memories, `{"content":"private"}`, 200)
	f.results = Results{Vectors: true, Hits: []Hit{{text(d["id"]), 1}}}
	f.s.Index = revokeDuringSearch{f, func() { f.request(t, remove, keys+"/"+id, "", 204) }}
	f.request(t, http.MethodGet, memories+"/search?query=x", "", 403)
}

func TestStaleHits(t *testing.T) {
	f := openFixture(t)
	f.memoryKey(t)
	for _, id := range []string{"archive", "locked", "expired", "foreign", "hidden"} {
		d := doc{"uid": owner, "memory_id": id, "tier": "long_term", "content": "secret", "status": "active", "source_state": "active", "processing_state": "processed"}
		switch id {
		case "archive":
			d["tier"] = "archive"
		case "locked":
			d["promotion"] = doc{"is_locked": true}
		case "expired":
			d["expires_at"] = f.s.Clock.Now()
		case "foreign":
			d["uid"] = "someone-else"
		case "hidden":
			d["status"] = "hidden"
		}
		f.seed(t, "memory_items/"+id, d)
		f.results.Hits = append(f.results.Hits, Hit{id, 1})
	}
	d := f.request(t, http.MethodGet, memories+"/vector/search?query=x", "", 200)
	if d["returned_count"] != 0.0 || strings.Contains(render(d), "secret") {
		t.Fatal("unsafe search projection")
	}
}

func TestMalformedKeyMetadata(t *testing.T) {
	f := openFixture(t)
	id := f.memoryKey(t)
	path := "dev_api_keys/" + id
	if _, err := f.b.Raw.Doc(path).Set(t.Context(), doc{"user_id": owner, "hashed_key": "invalid"}); err != nil {
		t.Fatal(err)
	}
	f.request(t, remove, keys+"/"+id, "", 503)
	if !f.b.Exists(t, path) {
		t.Fatal("deleted key without a confirmed deny marker")
	}
}

func TestTaskGeneration(t *testing.T) {
	f := openFixture(t)
	f.seed(t, "task_intelligence_control/state", doc{"account_generation": 7})
	d := f.request(t, create, actions, `{"description":"current generation"}`, 200)
	if f.get(t, "users/"+owner+"/action_items/"+text(d["id"]))["account_generation"] != int64(7) {
		t.Fatal("wrong generation")
	}
	f.seed(t, "task_intelligence_control/state", doc{"account_generation": -1})
	f.request(t, create, goalPath, `{"title":"rejected"}`, 409)
}

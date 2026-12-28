package insightstore

import (
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestPythonGraphCursor(t *testing.T) {
	t.Parallel()
	const python = "v3.eyJhY2NvdW50X2dlbmVyYXRpb24iOjEsImV4cGlyZXNfYXRfZXBvY2hfc2Vjb25kcyI6MTc2NzE0Mjk4MywiZmlsdGVyX2hhc2giOiJjYW5vbmljYWxfZ3JhcGhfdjI6dXBkYXRlZF9hdF9kZXNjOm1lbW9yeV9pZF9kZXNjOnN5bnRoZXRpYy1oZWFkIiwia2V5c2V0Ijp7ImNyZWF0ZWRfYXRfbXMiOjE3NjcxNDI5MjMxMjMwMDAsIm1lbW9yeV9pZCI6ImIifSwia2V5c2V0X29yZGVyIjpbImNyZWF0ZWRfYXRfZGVzYyIsIm1lbW9yeV9pZF9kZXNjIl0sInByb2plY3Rpb25fZ2VuZXJhdGlvbiI6MSwicmVhZF9tb2RlIjoiY2Fub25pY2FsX2dyYXBoIiwic2NoZW1hX3ZlcnNpb24iOjEsInNvdXJjZSI6ImNhbm9uaWNhbF9tZW1vcnlfZ3JhcGgiLCJ1aWQiOiJ1aWQtdGVzdC1pbnNpZ2h0cyJ9.1IbTFCUB5Ev_WbsOpzUaHgXudZ8Vkm2dtWYEwJOplEY"
	codec := cursorCodec{key: []byte("synthetic-cursor-key"), ttl: time.Minute}
	now := time.UnixMicro(1767142923123000).UTC()
	rev := revision{generation: 1, sequence: 1, commit: "synthetic-head"}
	got, err := codec.encode(testOwner, rev, now, now, "b")
	if err != nil || got != python {
		t.Fatalf("cursor = %q, %v", got, err)
	}
	stamp, id, valid := codec.decode(python, testOwner, rev, now)
	if !valid || id != "b" || !stamp.Equal(now) {
		t.Fatalf("decoded cursor = %v, %q, %v", stamp, id, valid)
	}
	for _, tc := range []struct {
		token, uid string
		now        time.Time
	}{
		{python, "uid-test-other", now},
		{python, testOwner, now.Add(61 * time.Second)},
		{python + "A", testOwner, now},
	} {
		if _, _, valid := codec.decode(tc.token, tc.uid, rev, tc.now); valid {
			t.Fatal("accepted invalid cursor")
		}
	}
}

func TestStoredGraphAssertions(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	f.put(t, "memory_state/head", head(1))
	const target = "ent_c0e923aaa0e2e6046a68"
	for _, tc := range []struct {
		id, version, planHash string
		args                  record
	}{
		{"v1", assertionV1, "c8bd11c9910dddf08477533ccc48367f49b3c92cce234cfc78f1b2d18c9f7981", record{"place": "Café"}},
		{"v2", assertionV2, "15a8c9ad753abbb6c00ebb3256126c9fe0e42847804ac72077837899444fa18f", record{strings.Repeat("x", 64): 1.0}},
	} {
		item := record{
			"uid": testOwner, "memory_id": tc.id, "account_generation": 1, "status": "active",
			"tier": "long_term", "processing_state": "processed", "source_state": "active",
			"updated_at": f.now, "promotion": record{}, "content": "Synthetic " + tc.id, "sensitivity_labels": []string{},
			"graph_ready": true, "graph_assertion_id": "assertion-" + tc.id, "graph_plan_hash": tc.planHash, "item_revision": 1,
			"content_hash": "content-hash", "ledger_commit_id": "synthetic-head", "ledger_sequence": 1,
			"subject_entity_id": "user", "predicate": "visited", "arguments": tc.args,
			"evidence": []record{{"evidence_id": "evidence"}},
		}
		data := record{
			"schema_version": tc.version, "uid": testOwner, "memory_id": tc.id, "assertion_id": "assertion-" + tc.id,
			"item_revision": 1, "content_hash": "content-hash", "evidence_ids": []string{"evidence"},
			"subject_entity_id": "user", "predicate": "visited", "arguments": tc.args, "graph_plan_hash": tc.planHash,
			"commit_id": "synthetic-head", "commit_sequence": 1, "created_at": f.now,
		}
		if tc.version == assertionV2 {
			data["subject"] = record{"entity_id": "user", "label": "User", "node_type": "person"}
			data["object"] = record{"entity_id": target, "label": "Café", "node_type": "place"}
			data["qualifiers"] = tc.args
		}
		f.put(t, "memory_items/"+tc.id, item)
		f.put(t, "memory_graph_assertions/"+tc.id, data)
	}
	const canonical = "/v1/knowledge-graph/canonical"
	resp := f.request(t, testOwner, http.MethodGet, canonical, "", 200)
	assertBody(t, resp, `"id":"edge_03e364ed45e03b0c70d56844"`)
	assertBody(t, resp, `"memory_ids":["v1","v2"]`)
	resp = f.request(t, testOwner, http.MethodGet, "/v1/knowledge-graph", "", 200)
	assertBody(t, resp, `"edge_count":1`)
	assertBody(t, resp, `"edge_limit":500`)
	snapshot, err := f.b.Raw.Doc("users/" + testOwner + "/memory_items/v1").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	item := snapshot.Data()
	item["item_revision"] = 2
	f.put(t, "memory_items/v1", item)
	resp = f.request(t, testOwner, http.MethodGet, canonical, "", 200)
	if strings.Contains(resp.Body.String(), `"memory_ids":["v1","v2"]`) {
		t.Fatalf("superseded assertion was returned: %s", resp.Body)
	}
	assertBody(t, resp, `"id":"edge_03e364ed45e03b0c70d56844","label":"visited","memory_ids":["v2"]`)
}

func TestCatalogOnlyItemNeedsNoAssertionRead(t *testing.T) {
	t.Parallel()
	row := docstore.ScanRow{Path: "users/" + testOwner + "/memory_items/a", Fields: record{
		"memory_id": "a", "uid": testOwner, "updated_at": time.Unix(5, 0), "status": "active", "tier": "long_term",
		"processing_state": "processed", "source_state": "active", "sensitivity_labels": []any{}, "promotion": record{}, "content": "hello",
	}}
	var page atlasPage
	// A zero transaction cannot perform I/O. A catalog-only row must never use it.
	visible, err := page.add(docstore.TenantReadTx{}, testOwner, row)
	if err != nil || !visible || len(page.catalog) != 1 {
		t.Fatalf("catalog=%v, visible=%v, err=%v", page.catalog, visible, err)
	}
}

func TestLegacyGraphCitationsWithoutHead(t *testing.T) {
	f := fixture(t)
	f.put(t, "knowledge_nodes/n", record{"id": "n", "label": "Team", "memory_ids": []string{"a", "b"}})
	graph := func() string {
		return f.request(t, testOwner, http.MethodGet, "/v1/knowledge-graph", "", 200).Body.String()
	}
	if strings.Contains(graph(), "Team") {
		t.Fatal("expected an empty graph")
	}
	f.put(t, "memories/a", record{"id": "a"})
	f.put(t, "memories/b", record{"id": "b"})
	f.put(t, "memory_historical_overrides/a", record{"status": "tombstoned"})
	if !strings.Contains(graph(), `"memory_ids":["b"]`) {
		t.Fatal("expected one citation")
	}
	f.put(t, "memory_items/b", record{"status": "tombstoned"})
	if strings.Contains(graph(), "Team") {
		t.Fatal("expected an empty graph")
	}
}

func TestLegacyGraphChecksEachFirstCitation(t *testing.T) {
	f := fixture(t)
	ids := make([]string, graphLimit+1)
	for i := range ids {
		ids[i] = fmt.Sprintf("a%04d", i)
	}
	f.put(t, "knowledge_nodes/all", record{"id": "all", "label": "All", "memory_ids": ids})
	f.put(t, "knowledge_nodes/team", record{"id": "team", "label": "Team", "memory_ids": []string{"z"}})
	f.put(t, "knowledge_nodes/removed", record{"id": "removed", "label": "Removed", "memory_ids": []string{"zz"}})
	f.put(t, "memories/z", record{"id": "z"})
	res := f.request(t, testOwner, http.MethodGet, "/v1/knowledge-graph", "", 200)
	assertBody(t, res, `"label":"Team"`)
	assertBody(t, res, `"node_count":2`)
	assertBody(t, res, `"truncated":true`)
}

func TestLegacyGraphCanonicalCitations(t *testing.T) {
	f := fixture(t)
	f.put(t, "memory_state/apply_control", record{"exists": true})
	f.put(t, "memory_items/new", record{"status": "active", "source_state": "active"})
	f.put(t, "memory_items/hidden", record{"status": "hidden"})
	f.put(t, "memory_items/replaced", record{"status": "superseded", "superseded_by": "new"})
	f.put(t, "memory_items/pending", record{"status": "superseded", "superseded_by": "missing"})
	ids := []string{"hidden", "replaced", "pending"}
	for _, id := range ids {
		f.put(t, "knowledge_nodes/"+id, record{"id": id, "label": id, "node_type": "organization", "memory_ids": []string{id}})
	}
	f.put(t, "memories/other", record{"id": "other"})
	if _, err := f.b.Raw.Doc("users/" + testOwner + "/memories/other").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	resp := f.request(t, testOwner, http.MethodGet, "/v1/knowledge-graph", "", 200)
	assertBody(t, resp, `"node_count":0`)
	for _, id := range ids {
		node, err := f.b.Raw.Doc("users/" + testOwner + "/knowledge_nodes/" + id).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		if got, ok := node.Data()["memory_ids"].([]any); !ok || len(got) != 1 || got[0] != id {
			t.Fatalf("stored citations = %v, want [%s]", got, id)
		}
	}
}

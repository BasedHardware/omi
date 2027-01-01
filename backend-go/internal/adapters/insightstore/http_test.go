package insightstore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const testOwner = "uid-test-insights"

type testFixture struct {
	b       docstoretest.Bench
	handler http.Handler
	now     time.Time
}

type markerGate struct{ store *docstore.Store }

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	row, err := g.store.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: row != nil, Status: row["wipe_status"]}, err
}

func fixture(t *testing.T) testFixture {
	t.Helper()
	b := docstoretest.Open(t)
	now := time.Date(2025, 12, 31, 1, 2, 3, 123000000, time.UTC)
	clk := clock.Fixed{T: now}
	s := New(b.Store, clk, func() string { return "advice-1" }, "synthetic-cursor-key", time.Minute)
	kit, err := apitest.Mount(insights.Unit(s), apitest.Deps{Gate: markerGate{b.Store}, Limiter: apitest.Unlimited{}, Clock: clk})
	if err != nil {
		t.Fatal(err)
	}
	return testFixture{b: b, handler: kit.Handler(), now: now}
}

func (f testFixture) put(t *testing.T, path string, fields record) {
	t.Helper()
	if _, err := f.b.Raw.Doc("users/"+testOwner+"/"+path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func (f testFixture) request(t *testing.T, uid, method, path, body string, expected int) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	if uid != "" {
		req.Header.Set("Authorization", apitest.Bearer(uid))
	}
	req.Header.Set("Content-Type", "application/json")
	out := httptest.NewRecorder()
	f.handler.ServeHTTP(out, req)
	if out.Code != expected {
		t.Fatalf("%s %s = %d %s, want %d", method, path, out.Code, out.Body, expected)
	}
	return out
}

func assertBody(t *testing.T, result *httptest.ResponseRecorder, want string) {
	t.Helper()
	if !strings.Contains(result.Body.String(), want) {
		t.Fatalf("response %s lacks %q", result.Body, want)
	}
}

func TestAdviceHTTP(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	const route = "/v1/advice"
	f.request(t, "", http.MethodGet, route, "", 401)
	created := f.request(t, testOwner, http.MethodPost, route, `{"content":" Walk "}`, 200)
	assertBody(t, created, `"created_at":"2025-12-31T01:02:03.123000Z"`)
	assertBody(t, created, `"content":"Walk"`)
	f.put(t, "advice/malformed", record{"created_at": f.now.Add(time.Second), "is_dismissed": false})
	result := f.request(t, testOwner, http.MethodGet, route+"?limit=1", "", 200)
	if strings.TrimSpace(result.Body.String()) != "[]" {
		t.Fatalf("malformed row must consume its slot: %s", result.Body)
	}
	result = f.request(t, testOwner, http.MethodGet, route+"?offset=1", "", 200)
	assertBody(t, result, `"id":"advice-1"`)
	item := route + "/advice-1"
	f.request(t, "uid-test-other", http.MethodPatch, item, `{"is_read":true}`, 404)
	f.request(t, testOwner, http.MethodPatch, item, `{"is_dismissed":true}`, 200)
	result = f.request(t, testOwner, http.MethodGet, route+"?category=other", "", 200)
	if strings.TrimSpace(result.Body.String()) != "[]" {
		t.Fatalf("dismissed row returned: %s", result.Body)
	}
	result = f.request(t, testOwner, http.MethodGet, route+"?include_dismissed=true", "", 200)
	assertBody(t, result, `"is_dismissed":true`)
	assertBody(t, f.request(t, testOwner, http.MethodPost, route+"/mark-all-read", "", 200), `"marked 1 as read"`)
	assertBody(t, f.request(t, testOwner, http.MethodPost, route+"/mark-all-read", "", 200), `"marked 0 as read"`)
	f.request(t, testOwner, http.MethodDelete, item, "", 200)
	f.request(t, testOwner, http.MethodDelete, item, "", 404)
}

func TestAdviceBatchAndOffset(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	for first := 0; first < 503; first += 250 {
		bulk := f.b.Raw.BulkWriter(t.Context())
		for i := first; i < min(503, first+250); i++ {
			ref := f.b.Raw.Doc(fmt.Sprintf("users/%s/advice/item-%03d", testOwner, i))
			_, err := bulk.Set(ref, record{
				"content": "Synthetic", "category": "other", "created_at": f.now,
				"updated_at": f.now, "is_read": false, "is_dismissed": false,
			})
			if err != nil {
				t.Fatal(err)
			}
		}
		bulk.End()
	}
	path := "/v1/advice"
	assertBody(t, f.request(t, testOwner, http.MethodGet, path+"?offset=501&limit=1", "", 200), `"id":"item-001"`)
	assertBody(t, f.request(t, testOwner, http.MethodPost, path+"/mark-all-read", "", 200), `"marked 503 as read"`)
	assertBody(t, f.request(t, testOwner, http.MethodGet, path+"?limit=1", "", 200), `"is_read":true`)
}

func TestWrappedHTTP(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	const path = "/v1/wrapped/2025"
	f.request(t, testOwner, http.MethodGet, "/v1/wrapped/abc", "", 422)
	f.request(t, testOwner, http.MethodGet, "/v1/wrapped/2024", "", 400)
	assertBody(t, f.request(t, testOwner, http.MethodGet, path, "", 200), `"status":"not_generated"`)
	f.put(t, "wrapped/2025", record{
		"status": "error", "error": "synthetic internal diagnosis",
		"progress": record{"pct": 0.5}, "result": record{"title": "Synthetic result"},
	})
	result := f.request(t, testOwner, http.MethodGet, path, "", 200)
	assertBody(t, result, `"error":"Failed to generate Wrapped. Please try again later."`)
	assertBody(t, result, `"result":{"title":"Synthetic result"}`)
	if strings.Contains(result.Body.String(), "diagnosis") {
		t.Fatalf("raw error in response: %s", result.Body)
	}
}

func TestCanonicalGraphHTTP(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	const path = "/v1/knowledge-graph/canonical"
	missing := f.request(t, testOwner, http.MethodGet, path, "", 503)
	if got := missing.Header().Get("X-Omi-Knowledge-Graph-State"); got != "unestablished" {
		t.Fatalf("absent head header = %q", got)
	}
	f.put(t, "memory_state/head", head(1))
	for _, id := range []string{"a", "b", "c", "d"} {
		item := record{"uid": testOwner, "memory_id": id, "account_generation": 1, "status": "active",
			"tier": "long_term", "processing_state": "processed", "source_state": "active",
			"updated_at": f.now, "promotion": record{}, "content": "Synthetic  " + id, "sensitivity_labels": []string{}}
		switch id {
		case "c":
			item["sensitivity_labels"] = []string{"credential"}
		case "d":
			item["sensitivity_labels"] = []string{"minor"}
		}
		f.put(t, "memory_items/"+id, item)
	}
	for _, label := range []string{"secret", "financial", "health", "intimate", "minors", "workplace_confidential", "identity_authentication"} {
		f.put(t, "memory_items/z-"+label, record{"uid": testOwner, "memory_id": "z-" + label, "account_generation": 1, "status": "active",
			"tier": "long_term", "processing_state": "processed", "source_state": "active",
			"updated_at": f.now, "promotion": record{}, "content": "Restricted " + label, "sensitivity_labels": []string{label}})
	}
	if all := f.request(t, testOwner, http.MethodGet, path, "", 200).Body.String(); strings.Contains(all, "Restricted") {
		t.Fatal(all)
	}
	first := f.request(t, testOwner, http.MethodGet, path+"?limit=1", "", 200)
	assertBody(t, first, `"label":"Synthetic b"`)
	assertBody(t, first, `"has_more":true`)
	var page insights.GraphPage
	if err := json.Unmarshal(first.Body.Bytes(), &page); err != nil || page.NextCursor == nil {
		t.Fatalf("page = %+v, %v", page, err)
	}
	next := path + "?limit=1&cursor=" + url.QueryEscape(*page.NextCursor)
	assertBody(t, f.request(t, testOwner, http.MethodGet, next, "", 200), `"label":"Synthetic a"`)
	f.put(t, "memory_state/head", head(2))
	f.request(t, testOwner, http.MethodGet, next, "", 400)
	f.request(t, testOwner, http.MethodGet, path+"?cursor=%20", "", 400)
}

func head(seq int) record {
	return record{"uid": testOwner, "source": "memory_state_head", "schema_version": 1,
		"account_generation": 1, "commit_sequence": seq, "head_commit_id": "synthetic-head"}
}

func TestLegacyGraphAndDelete(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	const path = "/v1/knowledge-graph"
	f.put(t, "memories/m", record{"id": "m"})
	f.put(t, "knowledge_nodes/a", record{"id": "a", "label": "Alpha", "memory_ids": []string{"m"}})
	f.put(t, "knowledge_nodes/b", record{"id": "b", "label": "Beta"})
	f.put(t, "knowledge_edges/link", record{"id": "link", "source_id": "a", "target_id": "b", "label": "related", "memory_ids": []string{"m"}})
	result := f.request(t, testOwner, http.MethodGet, path, "", 200)
	assertBody(t, result, `"edge_count":1`)
	assertBody(t, result, `"edge_limit":1000`)
	f.put(t, "memory_state/apply_control", record{"exists": true})
	f.put(t, "memory_items/m", record{"status": "tombstoned"})
	result = f.request(t, testOwner, http.MethodGet, path, "", 200)
	assertBody(t, result, `"edge_count":0`)
	assertBody(t, result, `"node_count":1`)
	f.put(t, "memory_state/head", record{"schema_version": 0})
	f.request(t, testOwner, http.MethodDelete, path, "", 503)
	f.put(t, "memory_state/head", head(1))
	f.request(t, testOwner, http.MethodDelete, path, "", 409)
	if _, err := f.b.Raw.Doc("users/" + testOwner + "/memory_state/head").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.put(t, "memory_graph_assertions/a", record{"schema_version": "malformed"})
	f.request(t, testOwner, http.MethodDelete, path, "", 409)
	if _, err := f.b.Raw.Doc("users/" + testOwner + "/memory_graph_assertions/a").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.request(t, "uid-test-other", http.MethodDelete, path, "", 200)
	if !f.b.Exists(t, "users/"+testOwner+"/knowledge_nodes/a") {
		t.Fatal("refused or cross-tenant delete removed a node")
	}
	assertBody(t, f.request(t, testOwner, http.MethodDelete, path, "", 200), `"status":"deleted"`)
	assertBody(t, f.request(t, testOwner, http.MethodGet, path, "", 200), `"node_count":0`)
}

func TestLegacyGraphDeleteBatchesNodesAndEdges(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	const root = "users/" + testOwner
	for first := 0; first < batchSize+1; first += 250 {
		bulk := f.b.Raw.BulkWriter(t.Context())
		for i := first; i < min(batchSize+1, first+250); i++ {
			path := fmt.Sprintf("%s/knowledge_nodes/node-%03d", root, i)
			if _, err := bulk.Set(f.b.Raw.Doc(path), record{"label": "Synthetic"}); err != nil {
				t.Fatal(err)
			}
		}
		bulk.End()
	}
	f.put(t, "knowledge_edges/edge", record{"source_id": "node-000", "target_id": "node-500"})

	result := f.request(t, testOwner, http.MethodDelete, "/v1/knowledge-graph", "", 200)
	assertBody(t, result, `"status":"deleted"`)
	for _, collection := range []string{"knowledge_nodes", "knowledge_edges"} {
		rows, err := f.b.Raw.Doc(root).Collection(collection).Limit(1).Documents(t.Context()).GetAll()
		if err != nil || len(rows) > 0 {
			t.Fatalf("%s after delete: %d row(s), %v", collection, len(rows), err)
		}
	}
}

func TestStoreDeletionFence(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	call := apitest.CallForTest(t, testOwner)
	s := New(f.b.Store, clock.Fixed{T: f.now}, func() string { return "fenced" }, "", time.Minute)
	f.b.Mark(t, testOwner, record{"wipe_status": "pending"})
	_, err := s.CreateAdvice(t.Context(), call, insights.AdviceDraft{Content: "Do not persist"})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || f.b.Exists(t, "users/"+testOwner+"/advice/fenced") {
		t.Fatalf("write fence = %v", err)
	}
	_, err = s.Wrapped(t.Context(), call, 2025)
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("read fence = %v", err)
	}
}

func TestAdviceLegacyTimestamps(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	f.put(t, "advice/legacy", record{
		"content": "Synthetic", "category": "other", "is_dismissed": false,
		"created_at": "2025-01-01", "updated_at": "2025-01-02T03:04:05.123",
	})
	result := f.request(t, testOwner, http.MethodGet, "/v1/advice", "", 200)
	assertBody(t, result, `"created_at":"2025-01-01T00:00:00"`)
	assertBody(t, result, `"updated_at":"2025-01-02T03:04:05.123000"`)
	result = f.request(t, testOwner, http.MethodPatch, "/v1/advice/legacy", `{"is_read":true}`, 200)
	assertBody(t, result, `"created_at":"2025-01-01T00:00:00"`)
	assertBody(t, result, `"updated_at":"2025-12-31T01:02:03.123000Z"`)
}

func TestAdviceStoredID(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	const path = "/v1/advice"
	row := record{"content": "Synthetic", "category": "other", "is_dismissed": false, "created_at": f.now, "updated_at": f.now}
	f.put(t, "advice/fallback", row)
	row["id"] = "stored"
	f.put(t, "advice/doc", row)
	row["id"] = nil
	f.put(t, "advice/invalid", row)
	list := f.request(t, testOwner, http.MethodGet, path, "", 200)
	assertBody(t, list, `"id":"fallback"`)
	assertBody(t, list, `"id":"stored"`)
	if strings.Count(list.Body.String(), `"id":`) != 2 {
		t.Fatalf("expected only valid rows: %s", list.Body)
	}
	const patch = `{"is_read":true}`
	assertBody(t, f.request(t, testOwner, http.MethodPatch, path+"/doc", patch, 200), `"id":"stored"`)
	f.request(t, testOwner, http.MethodPatch, path+"/invalid", patch, 404)
}

func TestAdvicePathOwnsMutationAndGraphDeleteLeavesAdvice(t *testing.T) {
	t.Parallel()
	f := fixture(t)
	for _, id := range []string{"target", "sibling"} {
		f.put(t, "advice/"+id, record{"id": "sibling", "content": id, "category": "other", "created_at": f.now, "updated_at": f.now, "is_read": false, "sentinel": id})
	}
	sibling := f.b.Raw.Doc("users/" + testOwner + "/advice/sibling")
	before, err := sibling.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	f.request(t, testOwner, http.MethodPatch, "/v1/advice/target", `{"is_read":true}`, 200)
	target, err := f.b.Raw.Doc("users/" + testOwner + "/advice/target").Get(t.Context())
	if err != nil || target.Data()["is_read"] != true || target.Data()["sentinel"] != "target" {
		t.Fatalf("target: %v %v", target, err)
	}
	f.request(t, testOwner, http.MethodDelete, "/v1/advice/target", "", 200)
	f.put(t, "knowledge_nodes/n", record{"id": "sibling"})
	f.request(t, testOwner, http.MethodDelete, "/v1/knowledge-graph", "", 200)
	after, err := sibling.Get(t.Context())
	if err != nil || !before.UpdateTime.Equal(after.UpdateTime) || f.b.Exists(t, "users/"+testOwner+"/advice/target") {
		t.Fatalf("wrong document changed: %v", err)
	}
}

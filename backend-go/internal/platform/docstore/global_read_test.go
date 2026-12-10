package docstore_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type catalogEntry struct {
	Name     string `firestore:"name"`
	Approved bool   `firestore:"approved"`
	Installs int    `firestore:"installs"`
}

func TestReadGlobalReadsANonTenantDocumentAndReportsAbsence(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, err := b.Raw.Doc("catalog/app-1").Set(t.Context(), map[string]any{"name": "one", "approved": true, "installs": 3}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("catalog/app-1/reviews/r1").Set(t.Context(), map[string]any{"name": "nested"}); err != nil {
		t.Fatal(err)
	}
	var got catalogEntry
	found, err := b.Store.ReadGlobal(t.Context(), ref(t, "catalog", "app-1"), &got)
	if err != nil || !found || got != (catalogEntry{Name: "one", Approved: true, Installs: 3}) {
		t.Fatalf("present document: %+v found=%v err=%v", got, found, err)
	}
	var nested catalogEntry
	found, err = b.Store.ReadGlobal(t.Context(), ref(t, "catalog", "app-1", "reviews", "r1"), &nested)
	if err != nil || !found || nested.Name != "nested" {
		t.Fatalf("nested global document: %+v found=%v err=%v", nested, found, err)
	}
	var absent catalogEntry
	found, err = b.Store.ReadGlobal(t.Context(), ref(t, "catalog", "missing"), &absent)
	if err != nil || found || absent != (catalogEntry{}) {
		t.Fatalf("an absent document is found=false with no error: %+v found=%v err=%v", absent, found, err)
	}
	var wrong struct {
		Name int `firestore:"name"`
	}
	_, err = b.Store.ReadGlobal(t.Context(), ref(t, "catalog", "app-1"), &wrong)
	if callErr, ok := errors.AsType[*docstore.CallError](err); !ok || callErr.Kind != docstore.KindRejected || callErr.Code != "Undecodable" {
		t.Fatalf("a document that does not fit dst: %v", err)
	}
}

func TestReadGlobalRefusesTenantDataAndTheDeletionMarker(t *testing.T) {
	t.Parallel()
	b := open(t)
	// The documents exist: the refusal is the path's, not an empty read.
	if _, err := b.Raw.Doc("users/uid-test-1").Set(t.Context(), map[string]any{"name": "profile"}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/uid-test-1/conversations/c1").Set(t.Context(), map[string]any{"name": "private"}); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, "uid-test-1", map[string]any{"wipe_status": "pending"})
	for name, tenant := range map[string]docstore.Ref{
		"a user document":      ref(t, "users", "uid-test-1"),
		"a document under one": ref(t, "users", "uid-test-1", "conversations", "c1"),
		"a deletion marker":    ref(t, docstore.MarkerCollection, "uid-test-1"),
		"the zero reference":   {},
	} {
		var got catalogEntry
		found, err := b.Store.ReadGlobal(t.Context(), tenant, &got)
		if !errors.Is(err, docstore.ErrPath) || found || got != (catalogEntry{}) {
			t.Errorf("%s: found=%v err=%v got=%+v, want ErrPath and nothing read", name, found, err, got)
		}
	}
}

func TestScanGlobalPagesOneRootCollectionWithAProjection(t *testing.T) {
	t.Parallel()
	b := open(t)
	for id, fields := range map[string]map[string]any{
		"a": {"name": "alpha", "approved": true, "installs": 5, "secret": "x"},
		"b": {"name": "beta", "approved": false, "installs": 9, "secret": "x"},
		"c": {"name": "gamma", "approved": true, "installs": 5, "secret": "x"},
		"d": {"name": "delta", "approved": true, "installs": 1, "secret": "x"},
	} {
		if _, err := b.Raw.Doc("catalog/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	// A collection of the same name under a tenant is not part of the root collection.
	if _, err := b.Raw.Doc("users/uid-test-1/catalog/z").Set(t.Context(), map[string]any{"name": "private", "approved": true, "installs": 7}); err != nil {
		t.Fatal(err)
	}
	scan := docstore.GroupScan{
		Collection: "catalog",
		Filters:    []docstore.Filter{{Field: "approved", Operator: "==", Value: true}},
		Orders:     []docstore.ScanOrder{{Field: "installs", Descending: true}},
		Fields:     []string{"name", "installs"},
		Limit:      2,
	}
	first, err := b.Store.ScanGlobal(t.Context(), scan)
	if err != nil || len(first) != 2 || first[0].Path != "catalog/a" || first[1].Path != "catalog/c" {
		t.Fatalf("first page (ties ordered by path): %+v %v", first, err)
	}
	if _, leaked := first[0].Fields["secret"]; leaked || first[0].Fields["name"] != "alpha" {
		t.Fatalf("a page holds only the projected fields: %+v", first[0].Fields)
	}
	scan.After, scan.AfterPath = []any{first[1].Fields["installs"]}, first[1].Path
	second, err := b.Store.ScanGlobal(t.Context(), scan)
	if err != nil || len(second) != 1 || second[0].Path != "catalog/d" {
		t.Fatalf("second page: %+v %v", second, err)
	}
	empty, err := b.Store.ScanGlobal(t.Context(), docstore.GroupScan{Collection: "nothing-here", Fields: []string{"name"}, Limit: 1})
	if err != nil || len(empty) != 0 {
		t.Fatalf("an empty collection: %+v %v", empty, err)
	}
}

func TestScanGlobalRefusesTenantCollectionsForeignCursorsAndUnboundedScans(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, err := b.Raw.Doc("users/uid-test-1").Set(t.Context(), map[string]any{"name": "profile"}); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, "uid-test-1", map[string]any{"wipe_status": "pending"})
	ok := docstore.GroupScan{Collection: "catalog", Fields: []string{"name"}, Limit: 10}
	for name, scan := range map[string]docstore.GroupScan{
		"the users collection":           {Collection: "users", Fields: []string{"name"}, Limit: 10},
		"the deletion markers":           {Collection: docstore.MarkerCollection, Fields: []string{"wipe_status"}, Limit: 10},
		"a collection under a tenant":    {Collection: "users/uid-test-1/conversations", Fields: []string{"name"}, Limit: 10},
		"a nested collection":            {Collection: "catalog/a/reviews", Fields: []string{"name"}, Limit: 10},
		"no collection":                  {Fields: []string{"name"}, Limit: 10},
		"no projection":                  {Collection: "catalog", Limit: 10},
		"no limit":                       {Collection: "catalog", Fields: []string{"name"}},
		"a limit over 500":               {Collection: "catalog", Fields: []string{"name"}, Limit: 501},
		"a cursor in a tenant":           with(ok, func(s *docstore.GroupScan) { s.AfterPath = "users/uid-test-1" }),
		"a cursor in another collection": with(ok, func(s *docstore.GroupScan) { s.AfterPath = "other/a" }),
		"a cursor below the collection":  with(ok, func(s *docstore.GroupScan) { s.AfterPath = "catalog/a/reviews/r1" }),
		"a cursor that is a collection":  with(ok, func(s *docstore.GroupScan) { s.AfterPath = "catalog" }),
		"cursor values with no path":     with(ok, func(s *docstore.GroupScan) { s.After = []any{1} }),
		"cursor values without orders":   with(ok, func(s *docstore.GroupScan) { s.After, s.AfterPath = []any{1}, "catalog/a" }),
	} {
		rows, err := b.Store.ScanGlobal(t.Context(), scan)
		if !errors.Is(err, docstore.ErrPath) || rows != nil {
			t.Errorf("%s: rows=%v err=%v, want ErrPath and nothing read", name, rows, err)
		}
	}
}

func with(scan docstore.GroupScan, change func(*docstore.GroupScan)) docstore.GroupScan {
	change(&scan)
	return scan
}

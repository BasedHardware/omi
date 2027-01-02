package docstore_test

import (
	"errors"
	"maps"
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
	empty, err := b.Store.ScanGlobal(t.Context(), docstore.GroupScan{Collection: "announcements", Fields: []string{"name"}, Limit: 1})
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
		"a limit over 501":               {Collection: "catalog", Fields: []string{"name"}, Limit: 502},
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

func TestScanGlobalChildrenPagesACollectionUnderANonTenantDocument(t *testing.T) {
	t.Parallel()
	b := open(t)
	for id, fields := range map[string]map[string]any{
		"t1": {"topic": "one", "count": 3, "secret": "x"},
		"t2": {"topic": "two", "count": 9, "secret": "x"},
		"t3": {"topic": "three", "count": 3, "secret": "x"},
	} {
		if _, err := b.Raw.Doc("trends/c1/topics/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	// Another category's topics, and a tenant's collection of the same name, are not read.
	if _, err := b.Raw.Doc("trends/c2/topics/z").Set(t.Context(), map[string]any{"topic": "other", "count": 50}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/uid-test-1/topics/z").Set(t.Context(), map[string]any{"topic": "private", "count": 60}); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, "uid-test-1", map[string]any{"wipe_status": "pending"})
	parent := ref(t, "trends", "c1")
	scan := docstore.GroupScan{
		Collection: "topics",
		Orders:     []docstore.ScanOrder{{Field: "count", Descending: true}},
		Fields:     []string{"topic", "count"},
		Limit:      2,
	}
	first, err := b.Store.ScanGlobalChildren(t.Context(), parent, scan)
	if err != nil || len(first) != 2 || first[0].Path != "trends/c1/topics/t2" || first[1].Path != "trends/c1/topics/t1" {
		t.Fatalf("first page (ties ordered by path): %+v %v", first, err)
	}
	if _, leaked := first[0].Fields["secret"]; leaked || first[0].Fields["topic"] != "two" {
		t.Fatalf("a page holds only the projected fields: %+v", first[0].Fields)
	}
	scan.After, scan.AfterPath = []any{first[1].Fields["count"]}, first[1].Path
	second, err := b.Store.ScanGlobalChildren(t.Context(), parent, scan)
	if err != nil || len(second) != 1 || second[0].Path != "trends/c1/topics/t3" {
		t.Fatalf("second page: %+v %v", second, err)
	}
	ok := docstore.GroupScan{Collection: "topics", Fields: []string{"topic"}, Limit: 10}
	for name, refused := range map[string]struct {
		parent docstore.Ref
		scan   docstore.GroupScan
	}{
		"a user as the parent":             {ref(t, "users", "uid-test-1"), ok},
		"a document under a user":          {ref(t, "users", "uid-test-1", "folders", "f1"), ok},
		"a deletion marker as the parent":  {ref(t, docstore.MarkerCollection, "uid-test-1"), ok},
		"the zero reference":               {docstore.Ref{}, ok},
		"a collection path":                {parent, with(ok, func(s *docstore.GroupScan) { s.Collection = "topics/t1/votes" })},
		"a dotted collection":              {parent, with(ok, func(s *docstore.GroupScan) { s.Collection = ".." })},
		"no projection":                    {parent, docstore.GroupScan{Collection: "topics", Limit: 10}},
		"no limit":                         {parent, docstore.GroupScan{Collection: "topics", Fields: []string{"topic"}}},
		"an excessive offset":              {parent, with(ok, func(s *docstore.GroupScan) { s.Offset = 501 })},
		"an offset with a cursor":          {parent, with(ok, func(s *docstore.GroupScan) { s.Offset, s.AfterPath = 1, "trends/c1/topics/t1" })},
		"a full document":                  {parent, docstore.GroupScan{Collection: "topics", FullDocument: true, Limit: 1}},
		"a limit over 500":                 {parent, with(ok, func(s *docstore.GroupScan) { s.Limit = 501 })},
		"a cursor in another category":     {parent, with(ok, func(s *docstore.GroupScan) { s.AfterPath = "trends/c2/topics/z" })},
		"a cursor in a tenant":             {parent, with(ok, func(s *docstore.GroupScan) { s.AfterPath = "users/uid-test-1/topics/z" })},
		"cursor values with no path":       {parent, with(ok, func(s *docstore.GroupScan) { s.After = []any{1} })},
		"cursor values without any orders": {parent, with(ok, func(s *docstore.GroupScan) { s.After, s.AfterPath = []any{1}, "trends/c1/topics/t1" })},
	} {
		rows, err := b.Store.ScanGlobalChildren(t.Context(), refused.parent, refused.scan)
		if !errors.Is(err, docstore.ErrPath) || rows != nil {
			t.Errorf("%s: rows=%v err=%v, want ErrPath and nothing read", name, rows, err)
		}
	}
}

func TestCountGlobalChildrenCountsMatchingDocumentsUnderANonTenantDocument(t *testing.T) {
	t.Parallel()
	b := open(t)
	for id, kind := range map[string]string{"h1": "chat", "h2": "memory", "h3": "chat", "h4": "external"} {
		if _, err := b.Raw.Doc("plugins/app-1/usage_history/"+id).Set(t.Context(), map[string]any{"type": kind}); err != nil {
			t.Fatal(err)
		}
	}
	// Another app's history, and a tenant's collection of the same name, are never counted.
	if _, err := b.Raw.Doc("plugins/app-2/usage_history/z").Set(t.Context(), map[string]any{"type": "chat"}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/uid-test-1/usage_history/z").Set(t.Context(), map[string]any{"type": "chat"}); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, "uid-test-1", map[string]any{"wipe_status": "pending"})
	parent := ref(t, "plugins", "app-1")
	chat := docstore.Filter{Field: "type", Operator: "==", Value: "chat"}
	for name, tc := range map[string]struct {
		parent     docstore.Ref
		collection string
		filters    []docstore.Filter
		want       int64
	}{
		"every entry":         {parent, "usage_history", nil, 4},
		"one type":            {parent, "usage_history", []docstore.Filter{chat}, 2},
		"a type nobody has":   {parent, "usage_history", []docstore.Filter{{Field: "type", Operator: "==", Value: "none"}}, 0},
		"an absent parent":    {ref(t, "plugins", "app-9"), "usage_history", nil, 0},
		"an empty collection": {parent, "announcements", nil, 0},
	} {
		got, err := b.Store.CountGlobalChildren(t.Context(), tc.parent, tc.collection, tc.filters...)
		if err != nil || got != tc.want {
			t.Errorf("%s: counted %d (%v), want %d", name, got, err, tc.want)
		}
	}
	for name, tc := range map[string]struct {
		parent     docstore.Ref
		collection string
	}{
		"a user as the parent":            {ref(t, "users", "uid-test-1"), "usage_history"},
		"a document under a user":         {ref(t, "users", "uid-test-1", "folders", "f1"), "usage_history"},
		"a deletion marker as the parent": {ref(t, docstore.MarkerCollection, "uid-test-1"), "x"},
		"the zero reference":              {docstore.Ref{}, "usage_history"},
		"no collection":                   {parent, ""},
		"a collection path":               {parent, "usage_history/h1/more"},
		"a dotted collection":             {parent, ".."},
	} {
		got, err := b.Store.CountGlobalChildren(t.Context(), tc.parent, tc.collection)
		if !errors.Is(err, docstore.ErrPath) || got != 0 {
			t.Errorf("%s: counted %d err=%v, want ErrPath and nothing counted", name, got, err)
		}
	}
}

func TestGlobalRootDeniedBeforeIO(t *testing.T) {
	t.Parallel()
	var store docstore.Store
	for _, root := range []string{"batch_pipeline_privacy", "desktop_releases", "legal_holds", "supportData", "adminData",
		"feedback_reports", "feedback_events", "dev_api_keys", "mcp_api_keys", "unlisted", "users", "account_deletions", "catalog_private", "llm_gateway_attempts", "desktop_beta_breakglass_audits"} {
		parent := ref(t, root, "id")
		found, readErr := store.ReadGlobal(t.Context(), parent, &catalogEntry{})
		rows, scanErr := store.ScanGlobal(t.Context(), docstore.GroupScan{Collection: root, Fields: []string{"name"}, Limit: 1})
		children, childErr := store.ScanGlobalChildren(t.Context(), parent, docstore.GroupScan{Collection: "topics", Fields: []string{"name"}, Limit: 1})
		count, countErr := store.CountGlobalChildren(t.Context(), parent, "topics")
		if found || rows != nil || children != nil || count != 0 {
			t.Errorf("%s returned data", root)
		}
		for op, err := range map[string]error{"read": readErr, "scan": scanErr, "children": childErr, "count": countErr} {
			if _, ok := errors.AsType[*docstore.GlobalPathError](err); !ok || !errors.Is(err, docstore.ErrPath) {
				t.Errorf("%s %s: %v", root, op, err)
			}
		}
	}
}

func TestGlobalReadableRoots(t *testing.T) {
	t.Parallel()
	b := open(t)
	for _, root := range []string{"catalog", "announcements", "plugins", "plugins_data", "trends", "omi_flags", "omi_flags_meta", "desktop_update_channels", "desktop_release_manifests", "desktop_preview_pointers", "desktop_preview_manifests", "desktop_update_policy"} {
		if found, err := b.Store.ReadGlobal(t.Context(), ref(t, root, "missing"), &catalogEntry{}); err != nil || found {
			t.Errorf("%s: found=%v err=%v", root, found, err)
		}
		if rows, err := b.Store.ScanGlobal(t.Context(), docstore.GroupScan{Collection: root, Fields: []string{"name"}, Limit: 1}); err != nil || len(rows) != 0 {
			t.Errorf("%s: rows=%v err=%v", root, rows, err)
		}
	}
}

func TestGlobalTelemetryReadsStayBounded(t *testing.T) {
	t.Parallel()
	var store docstore.Store
	for _, root := range []string{"client_telemetry_observations", "client_telemetry_dedup", "csat_config", "client_telemetry_days", "client_telemetry_day_shards", "csat_ratings"} {
		scan := docstore.GroupScan{Collection: root, Fields: []string{"owner"}, Limit: 1}
		if _, err := store.ScanGlobal(t.Context(), scan); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("scan %s: %v", root, err)
		}
	}
	for _, doc := range []docstore.Ref{
		ref(t, "csat_config", "private"),
		ref(t, "client_telemetry_observations", "event"),
		ref(t, "client_telemetry_dedup", "key"),
		ref(t, "client_telemetry_days", "2026-12-10"),
		ref(t, "client_telemetry_day_shards", "2026-12-10#s0"),
		ref(t, "client_telemetry_channel_roster", "actor", "private", "entry"),
	} {
		var dst map[string]any
		if _, err := store.ReadGlobal(t.Context(), doc, &dst); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("unexpected global read: %v", err)
		}
	}
}

func TestSupportAndReleaseReadsStayScoped(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx := t.Context()
	if _, _, err := b.Store.ReadSupportRecord(ctx, "users", "owner"); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("unexpected support root: %v", err)
	}
	if _, err := b.Raw.Doc("feedback_events/event").Set(ctx, map[string]any{"uid": "owner", "body": "private"}); err != nil {
		t.Fatal(err)
	}
	row, found, err := b.Store.ReadSupportRecord(ctx, "feedback_events", "event")
	if err != nil || !found || len(row) != 1 || row["uid"] != "owner" {
		t.Fatalf("event projection: %v %v", row, err)
	}
	if _, err := b.Store.DesktopReleases(ctx, 1, docstore.ScanRow{Path: "users/other", Fields: map[string]any{"build_number": 1}}); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("foreign release cursor: %v", err)
	}
}

func TestDesktopReleasesProjectsOnlyFeedFields(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx := t.Context()
	want := map[string]any{
		"version": "1.0", "build_number": int64(42), "download_url": "download", "manual_download_url": "manual",
		"ed_signature": "signature", "published_at": "2026-12-01", "changelog": "changes", "is_live": true, "is_critical": false, "channel": "stable",
	}
	fields := maps.Clone(want)
	fields["private_notes"] = "internal"
	if _, err := b.Raw.Doc("desktop_releases/build42").Set(ctx, fields); err != nil {
		t.Fatal(err)
	}
	rows, err := b.Store.DesktopReleases(ctx, 1, docstore.ScanRow{})
	if err != nil || len(rows) != 1 || !maps.Equal(rows[0].Fields, want) {
		t.Fatalf("release projection: %v %v", rows, err)
	}
}

func TestGlobalChildrenHonorPageOptions(t *testing.T) {
	t.Parallel()
	b := open(t)
	parent := ref(t, "trends", "c1")
	const prefix = "trends/c1/topics/"
	for _, id := range []string{"a", "b", "c"} {
		if _, err := b.Raw.Doc(prefix+id).Set(t.Context(), map[string]any{"count": 3}); err != nil {
			t.Fatal(err)
		}
	}
	base := docstore.GroupScan{Collection: "topics", Fields: []string{"count"}, Limit: 1}
	for _, tc := range []struct {
		name string
		scan docstore.GroupScan
		want string
	}{
		{"skip", with(base, func(s *docstore.GroupScan) { s.Offset = 1 }), "b"},
		{"inclusive", with(base, func(s *docstore.GroupScan) { s.StartPath = prefix + "c" }), "c"},
		{"descending ties", with(base, func(s *docstore.GroupScan) {
			s.Orders = []docstore.ScanOrder{{Field: "count", Descending: true}}
			s.DocumentIDDescending = true
		}), "c"},
	} {
		rows, err := b.Store.ScanGlobalChildren(t.Context(), parent, tc.scan)
		if err != nil || len(rows) != 1 || rows[0].Path != prefix+tc.want {
			t.Errorf("%s: got %v, %v, want %s", tc.name, rows, err, tc.want)
		}
	}
}

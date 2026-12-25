package convstore_test

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// These tests run against the Firestore emulator (scripts/with-firestore.sh). Each case is
// a window Python's get_conversations_without_photos streams, with the ids it returns read
// from the oracle on origin/main and Firestore's order; the case names are the pagefill taps
// they become when lane R records them.

type live struct{ owner string }

func (l live) Tenant() string { return l.owner }
func (live) Err() error       { return nil }

var base = time.Date(2026, 1, 10, 12, 0, 0, 0, time.UTC)

func hour(h int) time.Time { return base.Add(time.Duration(h) * time.Hour) }

// seed is the reader's collection, newest first in Firestore's created_at DESC, id DESC
// order: n (a string sorts above every timestamp), a, b, c, d, e, i, h, g, j, k, l, m (null).
// Firestore keeps timestamps to the microsecond, so k and l are the closest distinct keys.
func seed() map[string]map[string]any {
	row := func(created any, discarded bool, status, source string, extra map[string]any) map[string]any {
		r := map[string]any{"created_at": created, "discarded": discarded, "status": status, "source": source,
			"starred": false, "home_list_visible": false, "deleted": false, "recording": false, "home_hidden": false}
		maps.Copy(r, extra)
		return r
	}
	return map[string]map[string]any{
		"a": row(hour(9), false, "completed", "omi", map[string]any{"folder_id": "f1", "starred": true,
			"home_list_visible": true, "structured": map[string]any{"title": "A", "category": "work"}}),
		"b": row(hour(8), false, "processing", "omi", map[string]any{"home_list_visible": true}),
		"c": row(hour(7), true, "completed", "omi", map[string]any{"home_list_visible": true}),
		"d": row(hour(6), false, "completed", "phone", map[string]any{"folder_id": "f1"}),
		"e": row(hour(5), false, "failed", "omi", nil),
		"g": row(hour(4), false, "completed", "omi", map[string]any{"starred": true}),
		"h": row(hour(4), false, "completed", "omi", nil),
		"i": row(hour(4), false, "processing", "omi", nil),
		"j": row(hour(3), false, "completed", "phone", nil),
		"k": row(hour(2).Add(time.Microsecond), false, "completed", "omi", nil),
		"l": row(hour(2), false, "completed", "omi", nil),
		"m": row(nil, false, "completed", "omi", nil),
		"n": row("2026-01-01", true, "completed", "omi", nil),
		// No created_at: order_by('created_at') never returns it.
		"o": {"discarded": false, "status": "completed", "source": "omi"},
	}
}

func put(t *testing.T, b docstoretest.Bench, owner string, rows map[string]map[string]any) {
	t.Helper()
	w := b.Raw.BulkWriter(t.Context())
	for id, fields := range rows {
		if _, err := w.Set(b.Raw.Doc("users/"+owner+"/conversations/"+id), fields); err != nil {
			t.Fatal(err)
		}
	}
	w.End()
}

func read(t *testing.T, b docstoretest.Bench, owner string, fn func(readmodel.Source)) {
	t.Helper()
	err := b.Store.ReadTenant(t.Context(), live{owner}, func(tx docstore.TenantReadTx) error {
		fn(convstore.New(tx, owner, &readmodel.Budget{MaxDocuments: 25000}))
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func ids(rows []readmodel.Stored) []string {
	out := make([]string, len(rows))
	for i, row := range rows {
		out[i] = row.ID
	}
	return out
}

func eq(field string, value any) readmodel.Filter {
	return readmodel.Filter{Field: field, Op: "==", Value: value}
}
func in(field string, values ...string) readmodel.Filter {
	return readmodel.Filter{Field: field, Op: "in", Value: values}
}

func TestWindowReturnsPythonsIDsInPythonsOrder(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	put(t, b, "reader", seed())
	put(t, b, "other", map[string]map[string]any{"x": {"created_at": hour(10), "discarded": false, "status": "completed"}})
	visible := eq("discarded", false)
	statuses := in("status", "processing", "completed")
	cutoff, at2, at4 := hour(8), hour(2), hour(4)
	scout := []string{"created_at", "deleted", "home_hidden", "recording"}
	cases := []struct {
		name  string
		query readmodel.Query
		want  []string
	}{
		{"plain-page-one", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Limit: 4}, []string{"a", "b", "d", "i"}},
		{"plain-cursor-ties", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Limit: 3,
			After: &readmodel.Position{CreatedAt: at4, ID: "i"}}, []string{"h", "g", "j"}},
		{"plain-cursor-microsecond-to-end", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Limit: 5,
			After: &readmodel.Position{CreatedAt: hour(2).Add(time.Microsecond), ID: "k"}}, []string{"l", "m"}},
		{"default-status-single", readmodel.Query{Filters: []readmodel.Filter{visible, eq("status", "completed")}, Limit: 10},
			[]string{"a", "d", "h", "g", "j", "k", "l", "m"}},
		{"sources-single", readmodel.Query{Filters: []readmodel.Filter{visible, eq("source", "phone"), statuses}, Limit: 10},
			[]string{"d", "j"}},
		{"sources-in", readmodel.Query{Filters: []readmodel.Filter{visible, in("source", "omi", "phone"), eq("status", "completed")}, Limit: 3},
			[]string{"a", "d", "h"}},
		{"folder", readmodel.Query{Filters: []readmodel.Filter{visible, statuses, eq("folder_id", "f1")}, Limit: 10}, []string{"a", "d"}},
		{"starred", readmodel.Query{Filters: []readmodel.Filter{visible, statuses, eq("starred", true)}, Limit: 10}, []string{"a", "g"}},
		{"aware-dated", readmodel.Query{Filters: []readmodel.Filter{visible, statuses,
			{Field: "created_at", Op: ">=", Value: hour(4)}, {Field: "created_at", Op: "<=", Value: hour(8)}}, Limit: 10},
			[]string{"b", "d", "i", "h", "g"}},
		{"home-recent-branch", readmodel.Query{Filters: []readmodel.Filter{visible, eq("home_list_visible", true),
			{Field: "created_at", Op: ">", Value: cutoff}, statuses}, Limit: 10}, []string{"a"}},
		{"home-tail-branch-ties", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Limit: 4, At: &at4},
			[]string{"i", "h", "g", "j"}},
		{"home-tail-branch-null-key", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Limit: 5, At: &at2},
			[]string{"l", "m"}},
		{"archive-include-discarded", readmodel.Query{Filters: []readmodel.Filter{statuses}, Limit: 5},
			[]string{"n", "a", "b", "c", "d"}},
		{"lean-refill-scout", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Fields: scout, Limit: 3,
			After: &readmodel.Position{CreatedAt: hour(6), ID: "d"}}, []string{"i", "h", "g"}},
		{"offset-storage-rows", readmodel.Query{Filters: []readmodel.Filter{visible, statuses}, Limit: 2, Offset: 2},
			[]string{"d", "i"}},
	}
	read(t, b, "reader", func(src readmodel.Source) {
		for _, c := range cases {
			rows, err := window(src, c.query)
			if err != nil || !slices.Equal(ids(rows), c.want) {
				t.Errorf("%s: got %v %v, want %v", c.name, ids(rows), err, c.want)
				continue
			}
			for _, row := range rows {
				if row.UpdateTime.IsZero() {
					t.Errorf("%s: %s has no update time", c.name, row.ID)
				}
				if c.query.Fields != nil && !slices.ContainsFunc(c.query.Fields, func(f string) bool { _, ok := row.Fields[f]; return ok }) {
					t.Errorf("%s: %s lost its projection: %v", c.name, row.ID, row.Fields)
				}
				for key := range row.Fields {
					if c.query.Fields != nil && !slices.Contains(c.query.Fields, key) {
						t.Errorf("%s: %s carries unselected %q", c.name, row.ID, key)
					}
				}
			}
		}
	})
}

// A window longer than one docstore page (Python: limit + up to 512 hidden rows) reads as
// consecutive pages in the same snapshot, with ties split across the page boundary.
func TestWindowLongerThanAPageKeepsOrderAcrossPages(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	rows := map[string]map[string]any{}
	type key struct {
		at time.Time
		id string
	}
	var order []key
	for i := range 1100 {
		id, at := fmt.Sprintf("r%04d", i), base.Add(-time.Duration(i/2)*time.Second)
		rows[id] = map[string]any{"created_at": at, "discarded": false, "status": "completed"}
		order = append(order, key{at, id})
	}
	put(t, b, "bulk", rows)
	slices.SortFunc(order, func(x, y key) int { return cmp.Or(y.at.Compare(x.at), cmp.Compare(y.id, x.id)) })
	want := func(from, n int) []string {
		out := make([]string, n)
		for i := range n {
			out[i] = order[from+i].id
		}
		return out
	}
	filters := []readmodel.Filter{eq("discarded", false), eq("status", "completed")}
	read(t, b, "bulk", func(src readmodel.Source) {
		for name, c := range map[string]struct {
			q    readmodel.Query
			want []string
		}{
			"page-one-612":          {readmodel.Query{Filters: filters, Limit: 612}, want(0, 612)},
			"hidden-run-1012-after": {readmodel.Query{Filters: filters, Limit: 1012, After: &readmodel.Position{CreatedAt: order[0].at, ID: order[0].id}}, want(1, 1012)},
			"exactly-500":           {readmodel.Query{Filters: filters, Limit: 500}, want(0, 500)},
			"to-the-end":            {readmodel.Query{Filters: filters, Limit: 1012, After: &readmodel.Position{CreatedAt: order[599].at, ID: order[599].id}}, want(600, 500)},
		} {
			got, err := window(src, c.q)
			if err != nil || !slices.Equal(ids(got), c.want) {
				t.Errorf("%s: got %d rows %v, want %d", name, len(got), err, len(c.want))
			}
		}
	})
}

func TestHydrateGetAndPhotos(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	put(t, b, "reader", seed())
	photos := b.Raw.BulkWriter(t.Context())
	for _, id := range []string{"p2", "p0", "p1"} {
		if _, err := photos.Set(b.Raw.Doc("users/reader/conversations/a/photos/"+id), map[string]any{"base64": id}); err != nil {
			t.Fatal(err)
		}
	}
	for i := range 501 {
		if _, err := photos.Set(b.Raw.Doc(fmt.Sprintf("users/reader/conversations/d/photos/q%03d", i)), map[string]any{"n": int64(i)}); err != nil {
			t.Fatal(err)
		}
	}
	photos.End()
	read(t, b, "reader", func(src readmodel.Source) {
		got, err := src.Hydrate([]string{"a", "missing", "d", "a"}, nil)
		if err != nil || !slices.Equal(slices.Sorted(maps.Keys(got)), []string{"a", "d"}) || got["a"].Fields["status"] != "completed" ||
			got["d"].UpdateTime.IsZero() || got["d"].ID != "d" {
			t.Errorf("hydrate: %v %v", got, err)
		}
		got, err = src.Hydrate([]string{"a"}, []string{"status", "structured.title", "absent"})
		want := map[string]any{"status": "completed", "structured": map[string]any{"title": "A"}}
		if err != nil || fmt.Sprint(got["a"].Fields) != fmt.Sprint(want) {
			t.Errorf("projected hydrate: %v %v", got["a"].Fields, err)
		}
		row, found, err := src.Get("b")
		if err != nil || !found || row.ID != "b" || row.Fields["status"] != "processing" || row.UpdateTime.IsZero() {
			t.Errorf("get: %+v %v %v", row, found, err)
		}
		if _, found, err = src.Get("missing"); err != nil || found {
			t.Errorf("get missing: %v %v", found, err)
		}
		list, err := src.Photos("a")
		if err != nil || fmt.Sprint(list) != "[map[base64:p0] map[base64:p1] map[base64:p2]]" {
			t.Errorf("photos: %v %v", list, err)
		}
		if list, err = src.Photos("b"); err != nil || list == nil || len(list) != 0 {
			t.Errorf("no photos: %#v %v", list, err)
		}
		list, err = src.Photos("d")
		if last, ok := list[len(list)-1].(map[string]any); err != nil || len(list) != 501 || !ok || last["n"] != int64(500) {
			t.Errorf("501 photos: %d %v", len(list), err)
		}
	})
}

func TestSubscriptionParsesStatusAndPlanAsPython(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	future := base.Unix() + 3600
	paidUntil := func(plan, status string, end any) map[string]any {
		return map[string]any{"subscription": map[string]any{"plan": plan, "status": status, "current_period_end": end}}
	}
	// A prepaid grant is stored beside the subscription, never inside it.
	granted := func(user map[string]any, plan, status string, end time.Time) map[string]any {
		user["subscription_promo"] = map[string]any{"plan": plan, "status": status, "granted_at": base.Add(-time.Hour), "expires_at": end}
		return user
	}
	basic := func() map[string]any {
		return map[string]any{"subscription": map[string]any{"plan": "basic", "status": "active"}}
	}
	cases := map[string]struct {
		user          map[string]any // nil: no user document
		active, paid  bool
		corruptRecord bool
	}{
		"no-user":           {nil, true, false, false},
		"no-subscription":   {map[string]any{"name": "x"}, true, false, false},
		"empty-defaults":    {map[string]any{"subscription": map[string]any{}}, true, false, false},
		"legacy-free":       {map[string]any{"subscription": map[string]any{"plan": "free", "status": "active"}}, true, false, false},
		"pro-alias":         {paidUntil("pro", "active", future), true, true, false},
		"paid-active":       {paidUntil("unlimited_v2", "active", future), true, true, false},
		"paid-inactive":     {paidUntil("plus", "inactive", future), false, true, false},
		"paid-ends-now":     {paidUntil("plus", "active", base.Unix()), true, true, false},
		"paid-lapsed":       {paidUntil("plus", "active", base.Unix()-1), true, false, false},
		"paid-no-period":    {map[string]any{"subscription": map[string]any{"plan": "plus", "status": "active"}}, true, false, false},
		"paid-zero-period":  {paidUntil("plus", "active", int64(0)), true, false, false},
		"paid-whole-double": {paidUntil("plus", "active", float64(future)), true, true, false},
		"paid-half-double":  {paidUntil("plus", "active", float64(future)+0.5), false, false, true},
		"period-text":       {paidUntil("basic", "active", "soon"), false, false, true},
		"unknown-plan":      {map[string]any{"subscription": map[string]any{"plan": "gold"}}, false, false, true},
		"unknown-status":    {map[string]any{"subscription": map[string]any{"status": "trialing"}}, false, false, true},
		"null-plan":         {map[string]any{"subscription": map[string]any{"plan": nil}}, false, false, true},
		"grant-on-free":     {granted(basic(), "unlimited_v2", "active", base.Add(time.Hour)), true, true, false},
		"grant-only":        {granted(map[string]any{}, "unlimited_v2", "active", base.Add(time.Hour)), true, true, false},
		"grant-on-lapsed":   {granted(paidUntil("plus", "active", base.Unix()-1), "unlimited_v2", "active", base.Add(time.Hour)), true, true, false},
		"grant-on-no-end":   {granted(paidUntil("plus", "active", nil), "unlimited_v2", "active", base.Add(time.Hour)), true, true, false},
		"grant-on-zero-end": {granted(paidUntil("plus", "active", int64(0)), "unlimited_v2", "active", base.Add(time.Hour)), true, true, false},
		"grant-on-inactive": {granted(paidUntil("plus", "inactive", future), "unlimited_v2", "active", base.Add(time.Hour)), true, true, false},
		"revoked-on-no-end": {granted(paidUntil("plus", "active", nil), "unlimited_v2", "revoked", base.Add(time.Hour)), true, false, false},
		"grant-ended":       {granted(basic(), "unlimited_v2", "active", base), true, false, false},
		"grant-revoked":     {granted(basic(), "unlimited_v2", "revoked", base.Add(time.Hour)), true, false, false},
		"grant-unknown":     {granted(basic(), "gold", "active", base.Add(time.Hour)), true, false, false},
		"subscription-text": {map[string]any{"subscription": "basic"}, false, false, true},
	}
	for owner, c := range cases {
		if c.user != nil {
			if _, err := b.Raw.Doc("users/"+owner).Set(t.Context(), c.user); err != nil {
				t.Fatal(err)
			}
		}
	}
	for owner, c := range cases {
		read(t, b, owner, func(src readmodel.Source) {
			active, paid, err := src.Subscription(base)
			if active != c.active || paid != c.paid || errors.Is(err, convstore.ErrSubscription) != c.corruptRecord ||
				(err != nil && !c.corruptRecord) {
				t.Errorf("%s: got %v %v %v", owner, active, paid, err)
			}
		})
	}
}

// Page fill alone charges Window and Hydrate rows; convstore charges each document Get and
// Photos find, as budgeted_document_get does (+1 when it exists). Subscription charges none.
func TestChargesOnlyTheDocumentReadsItOwns(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	put(t, b, "reader", seed())
	if _, err := b.Raw.Doc("users/reader/conversations/a/photos/p0").Set(t.Context(), map[string]any{"base64": "x"}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/paid").Set(t.Context(), map[string]any{"subscription": map[string]any{"plan": "plus"}}); err != nil {
		t.Fatal(err)
	}
	for owner, steps := range map[string][]struct {
		name   string
		read   func(readmodel.Source) error
		charge int
	}{
		"reader": {
			{"window", func(s readmodel.Source) error { _, err := window(s, readmodel.Query{Limit: 5}); return err }, 0},
			{"hydrate", func(s readmodel.Source) error { _, err := s.Hydrate([]string{"a", "b"}, nil); return err }, 0},
			{"get existing", func(s readmodel.Source) error { _, _, err := s.Get("a"); return err }, 1},
			{"get missing", func(s readmodel.Source) error { _, _, err := s.Get("missing"); return err }, 0},
			{"one photo", func(s readmodel.Source) error { _, err := s.Photos("a"); return err }, 1},
			{"no photos", func(s readmodel.Source) error { _, err := s.Photos("b"); return err }, 0},
			{"no user document", func(s readmodel.Source) error { _, _, err := s.Subscription(base); return err }, 0},
		},
		"paid": {{"user document", func(s readmodel.Source) error { _, _, err := s.Subscription(base); return err }, 0}},
	} {
		budget := &readmodel.Budget{MaxDocuments: 25000}
		err := b.Store.ReadTenant(t.Context(), live{owner}, func(tx docstore.TenantReadTx) error {
			src := convstore.New(tx, owner, budget)
			for _, step := range steps {
				before := budget.Charged
				if err := step.read(src); err != nil || budget.Charged-before != step.charge {
					t.Errorf("%s: charged %d, want %d (%v)", step.name, budget.Charged-before, step.charge, err)
				}
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
}

// Tombstoned is resolve_snapshot's deleted_conversations/{id} get: one document, never charged.
func TestTombstonedReadsTheDeletionMarker(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	put(t, b, "reader", seed())
	if _, err := b.Raw.Doc("users/reader/deleted_conversations/gone").Set(t.Context(), map[string]any{"deleted_at": base}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/other/deleted_conversations/a").Set(t.Context(), map[string]any{"deleted_at": base}); err != nil {
		t.Fatal(err)
	}
	budget := &readmodel.Budget{MaxDocuments: 25000}
	ctx, cancel := context.WithCancel(t.Context())
	err := b.Store.ReadTenant(ctx, live{"reader"}, func(tx docstore.TenantReadTx) error {
		src := convstore.New(tx, "reader", budget)
		for id, want := range map[string]bool{"gone": true, "a": false, "never-written": false} {
			if got, err := src.Tombstoned(id); err != nil || got != want {
				t.Errorf("%s: got %v %v, want %v", id, got, err, want)
			}
		}
		if _, err := src.Tombstoned("a/b"); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("unaddressable id: %v", err)
		}
		cancel()
		if got, err := src.Tombstoned("gone"); err == nil || got {
			t.Errorf("read after cancel: %v %v", got, err)
		}
		return nil
	})
	if err == nil || budget.Charged != 0 {
		t.Fatalf("read: %v, charged %d", err, budget.Charged)
	}
}

// Get reads the marker with the row, so a detail read makes no second round trip for it: once Get
// has run, Tombstoned answers without a read, even after the snapshot can serve no more.
func TestGetReadsTheDeletionMarkerWithTheRow(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	put(t, b, "reader", seed())
	for _, id := range []string{"b", "purged"} {
		if _, err := b.Raw.Doc("users/reader/deleted_conversations/"+id).Set(t.Context(), map[string]any{"deleted_at": base}); err != nil {
			t.Fatal(err)
		}
	}
	ctx, cancel := context.WithCancel(t.Context())
	err := b.Store.ReadTenant(ctx, live{"reader"}, func(tx docstore.TenantReadTx) error {
		src := convstore.New(tx, "reader", &readmodel.Budget{MaxDocuments: 25000})
		for id, exists := range map[string]bool{"a": true, "b": true, "purged": false} {
			if _, found, err := src.Get(id); err != nil || found != exists {
				t.Errorf("get %s: %v %v", id, found, err)
			}
		}
		cancel()
		for id, want := range map[string]bool{"a": false, "b": true, "purged": true} {
			if gone, err := src.Tombstoned(id); err != nil || gone != want {
				t.Errorf("%s: gone %v, %v; want %v", id, gone, err, want)
			}
		}
		if _, _, err := src.Get("c"); !errors.Is(err, readmodel.ErrMarkerUnread) {
			t.Errorf("get after cancel: %v, want ErrMarkerUnread", err)
		}
		if _, err := src.Tombstoned("c"); !errors.Is(err, readmodel.ErrMarkerUnread) {
			t.Errorf("marker after cancel: %v, want ErrMarkerUnread", err)
		}
		return nil
	})
	if err == nil {
		t.Error("a cancelled snapshot committed")
	}
}

// A charge that overdraws the allowance fails the read, as Python's charge() raises.
func TestAnOverdrawnBudgetFailsTheRead(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	put(t, b, "reader", seed())
	budget := &readmodel.Budget{MaxDocuments: 1}
	err := b.Store.ReadTenant(t.Context(), live{"reader"}, func(tx docstore.TenantReadTx) error {
		src := convstore.New(tx, "reader", budget)
		if _, found, err := src.Get("a"); err != nil || !found {
			t.Errorf("within the allowance: %v %v", found, err)
		}
		if _, found, err := src.Get("missing"); err != nil || found {
			t.Errorf("a miss charges nothing: %v %v", found, err)
		}
		if _, _, err := src.Get("b"); !errors.Is(err, readmodel.ErrBudgetExhausted) {
			t.Errorf("overdrawn: %v", err)
		}
		return nil
	})
	if err != nil || budget.Charged != 2 {
		t.Fatalf("read: %v, charged %d", err, budget.Charged)
	}
}

// window collects a streamed window.
func window(src readmodel.Source, q readmodel.Query) ([]readmodel.Stored, error) {
	var rows []readmodel.Stored
	err := src.Window(q, func(s readmodel.Stored) (bool, error) {
		rows = append(rows, s)
		return false, nil
	})
	return rows, err
}

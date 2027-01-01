package convstore_test

import (
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// TestRecordedPythonTaps replays every convstore tap recorded from Python on the emulator,
// seeded with the case's own documents (given.firestore):
//   - a conversations window returns Python's ids in Python's order. The window's filters
//     and resume point are Python's own, from the case's page taps (pagefill goldens): the
//     page's query, its cursor bookmark or Home tail start, then after the previous window's
//     last row;
//   - a conversation, tombstone or owner document get finds what Python found, and a photos
//     read returns Python's photos;
//   - get_conversation finds the row and its photos as Python did;
//   - Go bills no more Firestore reads than Python: max(1, rows) per query (Firestore's
//     minimum of one read per query) and one per document get, against firestore_reads.
//
// Document gets and root queries of other readers (rollout cohorts, account deletion markers,
// the Home cutoff, correction overlays, transcript part blobs, admission jobs) are read back
// from the seeded store and must exist exactly where Python found them; their readers' own
// taps score the logic.
func TestRecordedPythonTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	pages := loadPages(t)
	var cases []string
	byCase := map[string][]readmodeltest.Tap{}
	for _, tap := range taps {
		if byCase[tap.Case] == nil {
			cases = append(cases, tap.Case)
		}
		byCase[tap.Case] = append(byCase[tap.Case], tap)
	}
	passed := 0
	for _, caseID := range cases {
		t.Run(caseID, func(t *testing.T) {
			r := newReplay(t, caseID, pages[caseID])
			for i, tap := range byCase[caseID] {
				name := fmt.Sprintf("%03d_%s", i, tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:])
				if t.Run(name, func(t *testing.T) { r.check(t, tap) }) {
					passed++
				}
			}
		})
	}
	t.Logf("convstore: %d of %d Python taps pass", passed, len(taps))
}

// replay is one case's seeded emulator and the windows Python streamed in it, in order.
type replay struct {
	bench   docstoretest.Bench
	given   readmodeltest.Given
	owner   string
	pages   []pageStart
	windows int                 // windows replayed so far
	last    *readmodel.Position // Python's last streamed row
}

func newReplay(t *testing.T, caseID string, pages []pageStart) *replay {
	t.Helper()
	g := readmodeltest.LoadGiven(t, caseID)
	b := docstoretest.Open(t)
	w := b.Raw.BulkWriter(t.Context())
	owner := ""
	for path, fields := range g.Documents {
		if _, err := w.Set(b.Raw.Doc(path), fields); err != nil {
			t.Fatal(err)
		}
		if parts := strings.Split(path, "/"); parts[0] == "users" && len(parts) >= 2 {
			owner = parts[1]
		}
	}
	w.End()
	return &replay{bench: b, given: g, owner: owner, pages: pages}
}

// read runs fn in one fenced read of the case's owner with a fresh budget.
func (r *replay) read(t *testing.T, fn func(readmodel.Source, *readmodel.Budget)) {
	t.Helper()
	budget := &readmodel.Budget{MaxDocuments: 25000}
	err := r.bench.Store.ReadTenant(t.Context(), live{r.owner}, func(tx docstore.TenantReadTx) error {
		fn(convstore.New(tx, r.owner, budget), budget)
		return nil
	})
	if err != nil {
		t.Fatalf("read: %v", err)
	}
}

func (r *replay) check(t *testing.T, tap readmodeltest.Tap) {
	t.Helper()
	in := readmodeltest.Input(t, tap)
	output, err := readmodeltest.DecodeValue(tap.Output)
	if tap.Output != nil && err != nil {
		t.Fatal(err)
	}
	out := as[map[string]any](output)
	pythonReads := -1
	if n, ok := out["firestore_reads"].(int64); ok {
		pythonReads = int(n)
	}
	billed := func(got int) {
		t.Helper()
		if pythonReads >= 0 && got > pythonReads {
			t.Errorf("%s: Go bills %d reads, Python %d", tap.Case, got, pythonReads)
		}
	}
	switch tap.Oracle {
	case "firestore:run_query":
		parent := as[string](in["parent"])
		want := strs(out["ids"])
		if parent == "users/"+r.owner {
			got := r.window(t, want)
			if !slices.Equal(got, want) {
				t.Errorf("%s window %d: Go %v, Python %v", tap.Case, r.windows, got, want)
			}
			billed(max(1, len(got)))
			return
		}
		if parent == "projects/<project>/databases/(default)/documents" {
			// A root collection query: transcribing_hold.read_admissions' job read (homeproject,
			// C10), not convstore's. Every document Python's query returned is in this store.
			for _, path := range want {
				if snap, err := r.bench.Raw.Doc(path).Get(t.Context()); err != nil || !snap.Exists() {
					t.Errorf("%s: Python's %s is not in the seeded store (%v)", tap.Case, path, err)
				}
			}
			return
		}
		id, ok := strings.CutPrefix(parent, "users/"+r.owner+"/conversations/")
		if !ok || strings.Contains(id, "/") {
			t.Fatalf("%s: query under %s: no convstore read", tap.Case, parent)
		}
		var photos []any
		r.read(t, func(s readmodel.Source, _ *readmodel.Budget) { photos = mustPhotos(t, s, id) })
		if len(photos) != len(want) {
			t.Errorf("%s photos of %s: Go %d, Python %v", tap.Case, id, len(photos), want)
		}
		billed(max(1, len(photos)))
	case "firestore:batch_get":
		r.checkGet(t, tap, strs(in["documents"]), strs(out["found"]))
		billed(len(strs(in["documents"])))
	case "database.conversations:get_conversation":
		id := as[string](in["conversation_id"])
		ret := as[map[string]any](readmodeltest.Return(t, tap))
		var found bool
		var photos []any
		r.read(t, func(s readmodel.Source, _ *readmodel.Budget) {
			var err error
			if _, found, err = s.Get(id); err != nil {
				t.Fatal(err)
			}
			if found {
				photos = mustPhotos(t, s, id)
			}
		})
		// A raise (MultipartTranscriptUnreadable) is Python's decode of a row it found: storedcodec's.
		if wantFound := ret != nil || tap.Error != ""; found != wantFound {
			t.Fatalf("%s get %s: Go found %v, Python %v (%s)", tap.Case, id, found, wantFound, tap.Error)
		}
		if ret != nil {
			if want := as[[]any](ret["photos"]); len(photos) != len(want) {
				t.Errorf("%s photos of %s: Go %d, Python %d", tap.Case, id, len(photos), len(want))
			}
		}
		reads := 1
		if found {
			reads += max(1, len(photos))
		}
		billed(reads)
	case "database.conversations:get_sync_redirected_conversation":
		// detailread's (C11) bridge resolution over Get and Tombstoned: each of its document
		// reads is its own batch_get tap above. Here: the source row and the target Python
		// returned exist in this store.
		id := as[string](in["conversation_id"])
		r.read(t, func(s readmodel.Source, _ *readmodel.Budget) {
			if _, found, err := s.Get(id); err != nil || !found {
				t.Fatalf("%s: source %s found %v, %v", tap.Case, id, found, err)
			}
			if ret, ok := readmodeltest.Return(t, tap).(map[string]any); ok {
				target := as[string](ret["id"])
				if _, found, err := s.Get(target); err != nil || !found {
					t.Fatalf("%s: target %s found %v, %v", tap.Case, target, found, err)
				}
			}
		})
	default:
		t.Fatalf("unhandled oracle %s", tap.Oracle)
	}
}

// checkGet replays one batch_get: through convstore where it is convstore's read, else as a
// plain read of the seeded document.
func (r *replay) checkGet(t *testing.T, tap readmodeltest.Tap, docs, wantFound []string) {
	t.Helper()
	prefix := "users/" + r.owner
	var found []string
	switch kind, ids := classify(docs, prefix); kind {
	case "conversations":
		r.read(t, func(s readmodel.Source, _ *readmodel.Budget) {
			got, err := s.Hydrate(ids, nil)
			if err != nil {
				t.Fatal(err)
			}
			for i, id := range ids {
				if _, ok := got[id]; ok {
					found = append(found, docs[i])
				}
			}
		})
	case "tombstones":
		r.read(t, func(s readmodel.Source, _ *readmodel.Budget) {
			for i, id := range ids {
				ok, err := s.Tombstoned(id)
				if err != nil {
					t.Fatal(err)
				}
				if ok {
					found = append(found, docs[i])
				}
			}
		})
	case "owner":
		// Subscription reads the owner's document and, like Python's lock heal, charges the
		// page budget nothing (TestSubscriptionOutsidePageBudget).
		r.read(t, func(s readmodel.Source, b *readmodel.Budget) {
			if _, _, err := s.Subscription(r.given.Clock); err != nil || b.Charged != 0 {
				t.Fatalf("subscription: charged %d (%v)", b.Charged, err)
			}
		})
		if snap, err := r.bench.Raw.Doc(docs[0]).Get(t.Context()); err == nil && snap.Exists() {
			found = docs
		}
	default:
		// Another reader's document (cohorts, deletion markers, Home cutoff, overlays, parts).
		for _, path := range docs {
			snap, err := r.bench.Raw.Doc(path).Get(t.Context())
			if err == nil && snap.Exists() {
				found = append(found, path)
			}
		}
	}
	if !slices.Equal(found, wantFound) && (len(found) > 0 || len(wantFound) > 0) {
		t.Errorf("%s get %v: Go found %v, Python %v", tap.Case, docs, found, wantFound)
	}
}

// classify names the convstore read a batch of document paths is, with their ids.
func classify(docs []string, prefix string) (string, []string) {
	kind := ""
	var ids []string
	for _, path := range docs {
		rest, ok := strings.CutPrefix(path, prefix)
		parts := strings.Split(strings.TrimPrefix(rest, "/"), "/")
		this := "other"
		switch {
		case ok && rest == "":
			this = "owner"
		case ok && len(parts) == 2 && parts[0] == "conversations":
			this = "conversations"
		case ok && len(parts) == 2 && parts[0] == "deleted_conversations":
			this = "tombstones"
		}
		if kind != "" && kind != this {
			return "other", nil
		}
		kind = this
		ids = append(ids, parts[len(parts)-1])
	}
	return kind, ids
}

func mustPhotos(t *testing.T, s readmodel.Source, id string) []any {
	t.Helper()
	photos, err := s.Photos(id)
	if err != nil {
		t.Fatal(err)
	}
	return photos
}

// window replays the next conversations window Python streamed in this case: Python's page
// query, from the page's start or after the previous window's last row, for as many rows as
// Python streamed (one when it streamed none, which must come back empty).
func (r *replay) window(t *testing.T, want []string) []string {
	t.Helper()
	page, first := r.assign(t)
	q := readmodel.Query{Filters: page.filters, Limit: max(1, len(want))}
	switch {
	case !first:
		q.After = r.last
	case page.after != nil:
		q.After = page.after
	case page.at != nil:
		q.At = page.at
	}
	var rows []readmodel.Stored
	r.read(t, func(s readmodel.Source, _ *readmodel.Budget) {
		var err error
		if rows, err = window(s, q); err != nil {
			t.Fatal(err)
		}
	})
	got := make([]string, len(rows))
	for i, row := range rows {
		got[i] = "users/" + r.owner + "/conversations/" + row.ID
	}
	for _, path := range want { // the next window resumes after Python's last row
		at := as[time.Time](r.given.Documents[path]["created_at"])
		r.last = &readmodel.Position{CreatedAt: at, ID: path[strings.LastIndex(path, "/")+1:]}
	}
	return got
}

// assign is the page the next window belongs to and whether it is that page's first window:
// one page takes every window; otherwise each page streamed one window (the Home branches).
func (r *replay) assign(t *testing.T) (pageStart, bool) {
	t.Helper()
	n := r.windows
	r.windows++
	switch {
	case len(r.pages) == 1:
		return r.pages[0], n == 0
	case n < len(r.pages):
		return r.pages[n], true
	}
	t.Fatalf("window %d: %d recorded pages, cannot place it", n, len(r.pages))
	return pageStart{}, false
}

// --- the pages, from the pagefill taps ---

// pageStart is one page read Python made: its query's filters in order, and where its first
// window starts (after a cursor bookmark, or at the Home tail's cutoff).
type pageStart struct {
	filters []readmodel.Filter
	after   *readmodel.Position
	at      *time.Time
}

func loadPages(t *testing.T) map[string][]pageStart {
	t.Helper()
	pages := map[string][]pageStart{}
	var bookmark *readmodel.Position
	for _, tap := range readmodeltest.Load(t, "../pagefill/testdata/goldens",
		"database.conversations:_collect_cursor_conversation_page", "database.conversations:_collect_visible_conversation_page") {
		in := readmodeltest.Input(t, tap)
		if tap.Oracle == "database.conversations:_collect_cursor_conversation_page" {
			// It runs inside the _collect_visible page that follows it.
			mark := as[map[string]any](in["bookmark"])
			at := as[time.Time](mark["created_at"])
			name := as[string](mark["__name__"])
			bookmark = &readmodel.Position{CreatedAt: at, ID: name}
			continue
		}
		p := pageStart{filters: queryFilters(t, in["conversations_ref"]), after: bookmark}
		bookmark = nil
		if first, ok := in["first_page_ref"].(map[string]any); ok {
			q := as[map[string]any](first["$query"])
			start := as[map[string]any](q["startAt"])
			values := as[[]any](start["values"])
			if before := as[bool](start["before"]); !before || len(values) != 1 {
				t.Fatalf("%s: first page starts %v", tap.Case, start)
			}
			at, ok := restValue(t, values[0]).(time.Time)
			if !ok {
				t.Fatalf("%s: start_at %v", tap.Case, values[0])
			}
			p.at = &at
		}
		pages[tap.Case] = append(pages[tap.Case], p)
	}
	return pages
}

// queryFilters is a recorded Firestore query's where clause as readmodel filters, in order.
func queryFilters(t *testing.T, ref any) []readmodel.Filter {
	t.Helper()
	q := as[map[string]any](as[map[string]any](ref)["$query"])
	where := as[map[string]any](q["where"])
	var leaves []any
	if composite, ok := where["compositeFilter"].(map[string]any); ok {
		if composite["op"] != "AND" {
			t.Fatalf("composite %v", composite["op"])
		}
		leaves = as[[]any](composite["filters"])
	} else if where != nil {
		leaves = []any{where}
	}
	ops := map[string]string{"EQUAL": "==", "IN": "in", "GREATER_THAN": ">", "GREATER_THAN_OR_EQUAL": ">=",
		"LESS_THAN": "<", "LESS_THAN_OR_EQUAL": "<="}
	var out []readmodel.Filter
	for _, leaf := range leaves {
		f := as[map[string]any](as[map[string]any](leaf)["fieldFilter"])
		field := as[string](as[map[string]any](f["field"])["fieldPath"])
		op, ok := ops[fmt.Sprint(f["op"])]
		if !ok {
			t.Fatalf("filter op %v", f["op"])
		}
		value := restValue(t, f["value"])
		if items, isList := value.([]any); isList {
			value = strs(items)
		}
		out = append(out, readmodel.Filter{Field: field, Op: op, Value: value})
	}
	return out
}

// restValue decodes a Firestore REST Value the recorder kept inside a recorded value.
func restValue(t *testing.T, v any) any {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	decoded, err := readmodeltest.DecodeValue(raw)
	if err != nil {
		t.Fatal(err)
	}
	return decoded
}

func strs(v any) []string {
	items := as[[]any](v)
	out := []string{}
	for _, item := range items {
		s := as[string](item)
		out = append(out, s)
	}
	return out
}

// as is v as a T, or T's zero value when v is not one (an absent or null recorded value).
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}

// TestSubscriptionOutsidePageBudget pins, on the capture-locked recording, that Python's list
// page reads the owner's document (the lock heal's entitlement read) without charging its
// ListReadBudget: every document the page charged is a row its window streamed. Go's
// Subscription charges nothing to match.
func TestSubscriptionOutsidePageBudget(t *testing.T) {
	const caseID = "conversations-read-capture-locked"
	streamed, ownerRead := 0, false
	for _, tap := range readmodeltest.Load(t, "testdata/goldens", "firestore:run_query", "firestore:batch_get") {
		if tap.Case != caseID {
			continue
		}
		in := readmodeltest.Input(t, tap)
		output, err := readmodeltest.DecodeValue(tap.Output)
		if err != nil {
			t.Fatal(err)
		}
		out := as[map[string]any](output)
		switch docs := strs(in["documents"]); {
		case tap.Oracle == "firestore:run_query":
			streamed += len(as[[]any](out["ids"]))
		case len(docs) == 1 && strings.Count(docs[0], "/") == 1 && strings.HasPrefix(docs[0], "users/"):
			ownerRead = len(as[[]any](out["found"])) == 1
		}
	}
	charged := 0
	for _, tap := range readmodeltest.Load(t, "../pagefill/testdata/goldens", "utils.other.list_budget:ListReadBudget.charge") {
		if tap.Case == caseID {
			charged += int(as[int64](readmodeltest.Input(t, tap)["documents"]))
		}
	}
	if !ownerRead || streamed != 1 || charged != streamed {
		t.Fatalf("recording: owner document read %v, rows streamed %d, Python charged %d", ownerRead, streamed, charged)
	}
	r := newReplay(t, caseID, nil)
	r.read(t, func(s readmodel.Source, b *readmodel.Budget) {
		if _, _, err := s.Subscription(r.given.Clock); err != nil || b.Charged != 0 {
			t.Fatalf("Go's Subscription charged %d documents (%v); Python's page charged it none", b.Charged, err)
		}
	})
}

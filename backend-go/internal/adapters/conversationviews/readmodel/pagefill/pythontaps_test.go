package pagefill

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// The page taps are replayed against the case's own seeded rows (given.firestore) through the
// fakeSource of oracle_test.go, in Firestore's order. The page's neighbours answer as Python
// did in the same case: is_visible_conversation from the recorded rowvisible taps and
// prepare_conversation_for_read from the recorded rowprep taps (a row Python never judged fails
// the replay). mint records the position; Python's next cursor is compared by its payload.
const (
	rowvisibleTaps = "../rowvisible/testdata/goldens"
	rowprepTaps    = "../rowprep/testdata/goldens"
)

// TestRecordedPythonTaps replays every pagefill tap recorded from Python: the budget's charge
// and check on the recorded state, and every page read (rows in order, has_more, storage and
// hidden rows, the next cursor's position, the Home branch, the error, the documents charged).
func TestRecordedPythonTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	nb := loadNeighbours(t)
	passed := 0
	for i, tap := range taps {
		name := fmt.Sprintf("%04d_%s_%s", i, tap.Case, tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:])
		if t.Run(name, func(t *testing.T) { checkPageTap(t, taps, i, nb) }) {
			passed++
		}
	}
	t.Logf("pagefill: %d of %d Python taps pass", passed, len(taps))
}

func checkPageTap(t *testing.T, taps []readmodeltest.Tap, i int, nb neighbours) {
	t.Helper()
	tap := taps[i]
	switch tap.Oracle {
	case "utils.other.list_budget:ListReadBudget.charge", "utils.other.list_budget:ListReadBudget.check",
		"utils.other.list_budget:ListReadBudget.mark_exhausted":
		checkBudgetTap(t, tap)
	case "database.conversations:get_conversations_without_photos", "database.conversations:get_home_hybrid_conversations":
		in := readmodeltest.Input(t, tap)
		got := replayPage(t, tap, in, nb)
		comparePage(t, tap, got, pageWant(t, tap, "cursor_page"))
		// A page Python aborted (it raised) leaves no finished window record to count, and its
		// request answers 500 whatever it charged: only its error is compared.
		if !isInner(in) && tap.Error == "" {
			want := pageCharge(t, tap.Case, as[string](in["uid"]))
			switch {
			case certifiedOwner(t, tap.Case):
				// A transcript-v1 certified owner: Python reads field-masked rows and re-reads each
				// in_progress row in full; Go reads each row once, for the same body. Go must not
				// charge more. P1 stays held while either transcript-v1 owner variable is set
				// (deploy/apid/waves.json), so this path is not served yet.
				if got.charged > want {
					t.Errorf("%s: Go charged %d documents, Python's page charged %d", tap.Case, got.charged, want)
				}
			case got.charged != want:
				t.Errorf("%s: Go charged %d documents, Python's page charged %d", tap.Case, got.charged, want)
			}
		}
	case "database.conversations:_collect_visible_conversation_page", "database.conversations:_collect_cursor_conversation_page":
		// An inner step of the page read that finishes after it: scored against Go's run of
		// that enclosing read.
		parent := enclosing(t, taps, i)
		got := replayPage(t, parent, readmodeltest.Input(t, parent), nb)
		if tap.Oracle == "database.conversations:_collect_cursor_conversation_page" {
			comparePage(t, tap, got, pageWant(t, tap, "report"))
		} else {
			comparePage(t, tap, got, pageWant(t, tap, "cursor_page"))
		}
	default:
		t.Fatalf("unhandled oracle %s", tap.Oracle)
	}
}

// enclosing is the page read a _collect_* tap ran inside: the next page tap of the same case.
func enclosing(t *testing.T, taps []readmodeltest.Tap, i int) readmodeltest.Tap {
	t.Helper()
	for _, next := range taps[i+1:] {
		if next.Case != taps[i].Case {
			break
		}
		if next.Oracle == "database.conversations:get_conversations_without_photos" {
			return next
		}
	}
	t.Fatalf("%s: no enclosing page read", taps[i].Case)
	return readmodeltest.Tap{}
}

// --- the budget ---

// checkBudgetTap replays ListReadBudget.charge or .check on the recorded state: docs_scanned
// and the exhaustion after the call must equal Python's. The recorder's budgets carry no
// deadline that passes, so the clock stays before it.
func checkBudgetTap(t *testing.T, tap readmodeltest.Tap) {
	t.Helper()
	in := readmodeltest.Input(t, tap)
	self := as[map[string]any](in["self"])
	b := &readmodel.Budget{MaxDocuments: atoi(t, self["_max_documents"]), Charged: atoi(t, self["docs_scanned"]),
		ReadDeadline: recordedNow.Add(time.Hour)}
	f := &filler{b: b, clk: &ticks{base: recordedNow}}
	if reason, ok := self["_exhaustion"].(string); ok {
		f.reason = reason
	}
	var err error
	switch {
	case strings.HasSuffix(tap.Oracle, ".charge"):
		err = f.charge(atoi(t, in["documents"]))
	case strings.HasSuffix(tap.Oracle, ".mark_exhausted"):
		// Python returns; the reason sticks and every later check raises it.
		if !isExhausted(f.exhaust(as[string](in["reason"]))) {
			t.Fatalf("%s: exhaust does not answer the sentinel", tap.Case)
		}
	default:
		err = f.check()
	}
	if tap.Error != "" {
		if !isExhausted(err) {
			t.Errorf("%s: Python raises %s; Go answers %v", tap.Case, tap.Error, err)
		}
		return
	}
	if err != nil {
		t.Errorf("%s: Go raises %v; Python returns", tap.Case, err)
	}
	after := self
	if m, ok := readmodeltest.Mutated(t, tap)["self"].(map[string]any); ok {
		after = m
	}
	if got, want := f.reason, as[string](after["_exhaustion"]); got != want {
		t.Errorf("%s: exhaustion %q, Python %q", tap.Case, got, want)
	}
	if got, want := b.Charged, atoi(t, after["docs_scanned"]); got != want {
		t.Errorf("%s: docs_scanned %d, Python %d", tap.Case, got, want)
	}
	if got, want := b.MaxDocuments-b.Charged, atoi(t, after["_remaining_documents"]); got != want {
		t.Errorf("%s: remaining %d, Python %d", tap.Case, got, want)
	}
}

func atoi(t *testing.T, v any) int {
	t.Helper()
	switch n := v.(type) {
	case int64:
		return int(n)
	case string:
		i, err := strconv.Atoi(n)
		if err != nil {
			t.Fatal(err)
		}
		return i
	}
	t.Fatalf("not an integer: %#v", v)
	return 0
}

// --- page reads ---

var recordedNow = time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC) // given.clock of every case

type page struct {
	ids     []string
	totals  readmodel.Checkpoint
	err     error
	charged int
	minted  map[string]readmodel.Position // token -> position
}

func isInner(in map[string]any) bool { _, ok := in["home_branch"].(string); return ok }

// replayPage runs Go's read for one recorded page call: Fill for a top-level call (legacy, or
// the hybrid Home read), and the branch read for a hybrid's inner recent or tail call.
func replayPage(t *testing.T, tap readmodeltest.Tap, in map[string]any, nb neighbours) page {
	t.Helper()
	uid := as[string](in["uid"])
	r := pageRequest(t, in)
	src := &fakeSource{rows: caseRows(t, tap.Case, uid)}
	opts := visibilityKey(in)
	out := page{minted: map[string]readmodel.Position{}}
	visible := func(fields map[string]any) (bool, error) {
		id := as[string](fields["id"])
		answer, ok := nb.visible[tap.Case][id+opts]
		if !ok {
			return false, fmt.Errorf("row %s: Python never judged its visibility with %s", id, opts)
		}
		if answer.raised != "" {
			return false, fmt.Errorf("row %s: %w: %s", id, errPythonRaises, answer.raised)
		}
		return answer.visible, nil
	}
	b := &readmodel.Budget{MaxDocuments: maxDocuments(t, tap.Case), ReadDeadline: recordedNow.Add(time.Hour)}
	parts := 0 // what the stubbed part loader charged, outside the page's own charge
	prepare := func(s readmodel.Stored) (readmodel.Row, bool, error) {
		p, ok := nb.prepared[tap.Case][s.ID]
		if !ok {
			return nil, false, fmt.Errorf("row %s: Python never prepared it", s.ID)
		}
		if p.err == "ListReadBudgetExhausted" {
			// The part loader's own reservation spent the budget (storedcodec charges it); the
			// fill only needs the sentinel to end the page truncated.
			return nil, false, fmt.Errorf("row %s: %w", s.ID, readmodel.ErrBudgetExhausted)
		}
		if p.err == "MultipartTranscriptUnreadable" {
			return nil, false, nil // Python's prepare_listed_conversation leaves this row out.
		}
		if p.err != "" {
			return nil, false, errors.New(p.err)
		}
		// The multipart loader charges every manifest part to the page budget (storedcodec).
		if manifest, ok := s.Fields["transcript_segments"].(map[string]any); ok {
			n := len(as[[]any](manifest["fingerprints"]))
			b.Charged += n
			parts += n
		}
		return p.row, p.row != nil, nil
	}
	mint := func(p readmodel.Position, branch string) string {
		token := fmt.Sprintf("%s|%s|%s", branch, p.CreatedAt.Format(time.RFC3339Nano), p.ID)
		out.minted[token] = p
		return token
	}
	var scout func(map[string]any) bool
	hideHome := as[bool](in["hide_home"])
	includeRecordings := as[bool](in["include_recordings"])
	scout = Scout(includeRecordings, hideHome) // OMI_LIST_LEAN_SKIP_ENABLED is unset in every case: on
	clk := &ticks{base: recordedNow}
	var cur *readmodel.Position
	if token, ok := in["cursor"].(string); ok {
		// The integration decodes the token (pagecursor); one Python refuses falls back to page
		// one, as _collect_visible_conversation_page does.
		cur = tokenPosition(token)
	}
	var result readmodel.PageResult
	var err error
	if branch, ok := in["home_branch"].(string); ok {
		cutoff := as[time.Time](in["home_cutoff"])
		f := &filler{src: src, r: r, visible: visible, prepare: prepare, mint: mint, b: b, clk: clk, scout: scout}
		result.Checkpoint, _, err = f.read(branch, r.Limit, cur, &cutoff, 0)
		result.Rows = f.rows
	} else {
		var m readmodel.HomeMode
		if cutoff, ok := in["cutoff_at"].(time.Time); ok {
			m = readmodel.HomeMode{DefaultHome: true, V3Home: true, Arm: "indexed", Echo: true, Cutoff: &cutoff}
		}
		result, err = Fill(src, r, m, nil, cur, visible, scout, prepare, mint, b, clk)
	}
	out.totals, out.err, out.charged = result.Checkpoint, err, b.Charged-parts
	for _, row := range result.Rows {
		id := as[string](row["id"])
		out.ids = append(out.ids, id)
	}
	return out
}

// certifiedOwner reports whether the case certifies its owner for the transcript-v1 list
// (OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS).
func certifiedOwner(t *testing.T, caseID string) bool {
	t.Helper()
	return readmodeltest.LoadGiven(t, caseID).Env["OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS"] != ""
}

// maxDocuments is the case's page budget: OMI_LIST_READ_MAX_DOCUMENTS, else 25,000.
func maxDocuments(t *testing.T, caseID string) int {
	t.Helper()
	if raw, ok := readmodeltest.LoadGiven(t, caseID).Env["OMI_LIST_READ_MAX_DOCUMENTS"]; ok {
		return atoi(t, raw)
	}
	return 25000
}

// pageRequest is the list request a recorded page call carries.
func pageRequest(t *testing.T, in map[string]any) readmodel.ListRequest {
	t.Helper()
	r := readmodel.ListRequest{Owner: as[string](in["uid"]), Limit: atoi(t, in["limit"]), Now: recordedNow}
	if offset, ok := in["offset"]; ok && offset != nil {
		r.Offset = atoi(t, offset)
	}
	r.Statuses, r.Sources = strs(in["statuses"]), strs(in["sources"])
	r.IncludeDiscarded = as[bool](in["include_discarded"])
	r.Start, r.StartNaive = dateBound(in["start_date"])
	r.End, r.EndNaive = dateBound(in["end_date"])
	if folder, ok := in["folder_id"].(string); ok {
		r.FolderID = &folder
	}
	if starred, ok := in["starred"].(bool); ok {
		r.Starred = &starred
	}
	if (in["start_date"] != nil && r.Start == nil) || (in["end_date"] != nil && r.End == nil) {
		t.Fatalf("unhandled date bound %#v %#v", in["start_date"], in["end_date"])
	}
	return r
}

// dateBound is a recorded date filter: an aware time, or a naive one ({"$naive": ...}), which
// Firestore reads as UTC.
func dateBound(v any) (*time.Time, bool) {
	if at, ok := v.(time.Time); ok {
		return &at, false
	}
	if m, ok := v.(map[string]any); ok {
		if at, ok := m["$naive"].(time.Time); ok && len(m) == 1 {
			return &at, true
		}
	}
	return nil, false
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

// visibilityKey is the is_visible_conversation options a page call passes.
func visibilityKey(in map[string]any) string {
	var b strings.Builder
	for _, name := range []string{"include_discarded", "include_recordings", "hide_home", "capture_only", "show_held"} {
		v := as[bool](in[name])
		fmt.Fprintf(&b, "|%s=%t", name, v)
	}
	return b.String()
}

// caseRows is the owner's conversations collection as seeded, in Firestore's order.
func caseRows(t *testing.T, caseID, uid string) []readmodel.Stored {
	t.Helper()
	g := readmodeltest.LoadGiven(t, caseID)
	var rows []readmodel.Stored
	for path, fields := range g.Documents {
		parts := strings.Split(path, "/")
		if len(parts) == 4 && parts[0] == "users" && parts[1] == uid && parts[2] == "conversations" {
			rows = append(rows, readmodel.Stored{ID: parts[3], Fields: fields})
		}
	}
	sort.SliceStable(rows, func(i, j int) bool { return less(rows[j], rows[i]) })
	return rows
}

// cursorPosition is the position a Python-minted token carries.
func cursorPosition(t *testing.T, token string) *readmodel.Position {
	t.Helper()
	p := tokenPosition(token)
	if p == nil {
		t.Fatalf("cursor %q: not a Python-minted token", token)
	}
	return p
}

// tokenPosition is a token's payload position after its 32-byte MAC, or nil when it has none.
// The MAC and scope are pagecursor's to check; every recorded token but the tampered one is
// Python's own for that page.
func tokenPosition(token string) *readmodel.Position {
	raw, err := base64.RawURLEncoding.DecodeString(token)
	if err != nil || len(raw) <= 32 {
		return nil
	}
	var payload struct {
		TS string `json:"ts"`
		ID string `json:"id"`
	}
	if json.Unmarshal(raw[32:], &payload) != nil {
		return nil
	}
	at, err := time.Parse(time.RFC3339Nano, payload.TS)
	if err != nil {
		return nil
	}
	return &readmodel.Position{CreatedAt: at.UTC(), ID: payload.ID}
}

type want struct {
	ids    []string
	totals map[string]any
	err    string
}

func pageWant(t *testing.T, tap readmodeltest.Tap, totals string) want {
	t.Helper()
	w := want{err: tap.Error}
	if tap.Error != "" {
		return w
	}
	rows := as[[]any](readmodeltest.Return(t, tap))
	if tap.Oracle == "database.conversations:_collect_cursor_conversation_page" {
		rows = as[[]any](rows[0])
	}
	for _, row := range rows {
		id := as[string](as[map[string]any](row)["id"])
		w.ids = append(w.ids, id)
	}
	w.totals = as[map[string]any](readmodeltest.Mutated(t, tap)[totals])
	return w
}

func comparePage(t *testing.T, tap readmodeltest.Tap, got page, w want) {
	t.Helper()
	if w.err != "" {
		if got.err == nil || !strings.Contains(got.err.Error(), strings.SplitN(w.err, ":", 2)[0]) {
			t.Errorf("%s: Python raises %s; Go answers %v", tap.Case, w.err, got.err)
		}
		// A TypeError in these pages is is_visible_conversation's: it must reach Fill as the raise.
		if strings.HasPrefix(w.err, "TypeError") && !errors.Is(got.err, errPythonRaises) {
			t.Errorf("%s: Python raises %s; Go's error %v is not the visibility raise", tap.Case, w.err, got.err)
		}
		// Python's whole page raises: Go serves no partial page either.
		if len(got.ids) > 0 {
			t.Errorf("%s: Python raises %s; Go still serves %v", tap.Case, w.err, got.ids)
		}
		return
	}
	if got.err != nil {
		t.Fatalf("%s: Go errors %v", tap.Case, got.err)
	}
	if strings.Join(got.ids, ",") != strings.Join(w.ids, ",") {
		t.Errorf("%s rows: Go %v, Python %v", tap.Case, got.ids, w.ids)
	}
	c := got.totals
	gotTotals := map[string]any{"has_more": c.HasMore, "storage_rows": int64(c.StorageRows), "hidden_rows": int64(c.HiddenRows)}
	wantTotals := map[string]any{"has_more": w.totals["has_more"], "storage_rows": w.totals["storage_rows"], "hidden_rows": w.totals["hidden_rows"]}
	if branch, ok := w.totals["home_branch"]; ok {
		gotTotals["home_branch"], wantTotals["home_branch"] = c.Branch, branch
	}
	readmodeltest.Equal(t, tap, gotTotals, wantTotals)
	if _, reported := w.totals["next_cursor"]; !reported {
		return
	}
	token := as[string](w.totals["next_cursor"])
	switch {
	case token == "" && c.NextCursor != "":
		t.Errorf("%s next cursor: Go %s, Python none", tap.Case, c.NextCursor)
	case token != "" && got.minted[c.NextCursor] != *cursorPosition(t, token):
		t.Errorf("%s next cursor: Go %q, Python at %v", tap.Case, c.NextCursor, *cursorPosition(t, token))
	}
}

// pageCharge is what Python's page fill charged in this case: one per row its windows
// streamed and one per conversation its lean refill hydrated, from the case's recorded
// Firestore calls (convstore taps). Reads of other documents (owner facts, part blobs) are
// charged by their own readers, as in Go.
func pageCharge(t *testing.T, caseID, uid string) int {
	t.Helper()
	n := 0
	for _, tap := range readmodeltest.Load(t, "../convstore/testdata/goldens", "firestore:run_query", "firestore:batch_get") {
		if tap.Case != caseID {
			continue
		}
		in := readmodeltest.Input(t, tap)
		output, err := readmodeltest.DecodeValue(tap.Output)
		if err != nil {
			t.Fatal(err)
		}
		o := as[map[string]any](output)
		switch tap.Oracle {
		case "firestore:run_query":
			if in["parent"] == "users/"+uid {
				ids := as[[]any](o["ids"])
				n += len(ids)
			}
		case "firestore:batch_get":
			docs := as[[]any](in["documents"])
			if in["mask"] == nil && len(docs) > 0 && allConversations(docs, uid) {
				found := as[[]any](o["found"])
				n += len(found)
			}
		}
	}
	return n
}

func allConversations(docs []any, uid string) bool {
	for _, d := range docs {
		s := as[string](d)
		parts := strings.Split(s, "/")
		if len(parts) != 4 || parts[1] != uid || parts[2] != "conversations" {
			return false
		}
	}
	return true
}

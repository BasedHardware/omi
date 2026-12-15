package pagefill

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// The goldens in testdata/oracle.json come from Python's own readers run on synthetic rows
// (testdata/record_oracle.py). They stand in for lane R's taps until readmodel.LoadTaps lands;
// each case name is the tap name it becomes.

type stamp struct {
	TS int64 `json:"ts"`
}

func (s *stamp) time() *time.Time {
	if s == nil {
		return nil
	}
	t := time.UnixMicro(s.TS).UTC()
	return &t
}

type pyWindow struct {
	Filters [][3]json.RawMessage `json:"filters"`
	Limit   *int                 `json:"limit"`
	Offset  int                  `json:"offset"`
	After   *struct {
		TS int64  `json:"ts"`
		ID string `json:"id"`
	} `json:"after"`
	At     *stamp   `json:"at"`
	Fields []string `json:"fields"`
	First  *string  `json:"first"`
	Pulled int      `json:"pulled"`
}

type oracleCase struct {
	Name    string   `json:"name"`
	Data    string   `json:"data"`
	Hidden  []string `json:"hidden"`
	Scouted []string `json:"scouted"`
	Params  struct {
		Limit             int      `json:"limit"`
		IncludeDiscarded  bool     `json:"include_discarded"`
		Statuses          []string `json:"statuses"`
		Sources           []string `json:"sources"`
		Start             *stamp   `json:"start"`
		End               *stamp   `json:"end"`
		FolderID          *string  `json:"folder_id"`
		Starred           *bool    `json:"starred"`
		HideHome          bool     `json:"hide_home"`
		IncludeRecordings bool     `json:"include_recordings"`
		Lever             bool     `json:"lever"`
		Lean              bool     `json:"lean"`
		MaxDocs           int      `json:"max_docs"`
		Deadline          int64    `json:"deadline"`
		Cutoff            *stamp   `json:"cutoff"`
		Cursor            *string  `json:"cursor"`
	} `json:"params"`
	Expect struct {
		Error    *string    `json:"error"`
		Windows  []pyWindow `json:"windows"`
		Hydrates []struct {
			IDs    []string `json:"ids"`
			Fields []string `json:"fields"`
		} `json:"hydrates"`
		Prepared  [][2]json.RawMessage `json:"prepared"`
		Page      map[string]any       `json:"page"`
		Truncated bool                 `json:"truncated"`
		Charged   int                  `json:"charged"`
		Ticks     int                  `json:"ticks"`
	} `json:"expect"`
}

type oracle struct {
	Datasets map[string][]map[string]any `json:"datasets"`
	Cases    []oracleCase                `json:"cases"`
}

func loadOracle(t *testing.T) oracle {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle.json")
	if err != nil {
		t.Fatal(err)
	}
	var o oracle
	if err := json.Unmarshal(raw, &o); err != nil {
		t.Fatal(err)
	}
	return o
}

// decodeRow turns a recorded row into what docstore decodes: created_at as time.Time.
func decodeRow(row map[string]any) readmodel.Stored {
	fields := make(map[string]any, len(row))
	for k, v := range row {
		if m, ok := v.(map[string]any); ok && len(m) == 1 && m["ts"] != nil {
			ts, isNumber := m["ts"].(float64)
			if !isNumber {
				panic(fmt.Sprintf("bad stamp %v", m))
			}
			v = time.UnixMicro(int64(ts)).UTC()
		}
		fields[k] = v
	}
	return readmodel.Stored{ID: idOf(fields), Fields: fields}
}

// fakeSource answers windows from the recorded rows in Firestore's order and logs every read.
type fakeSource struct {
	rows     []readmodel.Stored
	windows  []readmodel.Query
	results  [][]readmodel.Stored
	hydrates [][]string
}

func newSource(rows []map[string]any) *fakeSource {
	s := &fakeSource{}
	for _, row := range rows {
		s.rows = append(s.rows, decodeRow(row))
	}
	sort.SliceStable(s.rows, func(i, j int) bool { return less(s.rows[j], s.rows[i]) })
	return s
}

// idOf is a recorded row's id field.
func idOf(fields map[string]any) string {
	id, ok := fields["id"].(string)
	if !ok {
		panic(fmt.Sprintf("row without an id: %v", fields))
	}
	return id
}

func key(s readmodel.Stored) (time.Time, string) {
	at, ok := s.Fields["created_at"].(time.Time)
	if !ok {
		panic("synthetic rows all have a timestamp created_at")
	}
	return at, s.ID
}

func less(a, b readmodel.Stored) bool {
	at, aid := key(a)
	bt, bid := key(b)
	if !at.Equal(bt) {
		return at.Before(bt)
	}
	return aid < bid
}

func compare(v, want any) (int, bool) {
	switch w := want.(type) {
	case time.Time:
		t, ok := v.(time.Time)
		return t.Compare(w), ok
	case string:
		s, ok := v.(string)
		return strings.Compare(s, w), ok
	case bool:
		b, ok := v.(bool)
		if !ok || b != w {
			return 1, ok
		}
		return 0, true
	}
	panic(fmt.Sprintf("unhandled filter value %T", want))
}

func match(fields map[string]any, f readmodel.Filter) bool {
	v, present := fields[f.Field]
	if !present {
		return false
	}
	if f.Op == "in" {
		values, ok := f.Value.([]string)
		return ok && slices.Contains(values, fmt.Sprint(v))
	}
	c, ok := compare(v, f.Value)
	if !ok {
		return false
	}
	switch f.Op {
	case "==":
		return c == 0
	case ">":
		return c > 0
	case ">=":
		return c >= 0
	case "<=":
		return c <= 0
	}
	panic("unhandled op " + f.Op)
}

// Window streams the matching rows to each and records the window and the rows each saw: a
// read stops at the row each stops at, as Firestore's streamed query does.
func (s *fakeSource) Window(q readmodel.Query, each func(readmodel.Stored) (bool, error)) error {
	var out []readmodel.Stored
	for _, row := range s.rows {
		ok := true
		for _, f := range q.Filters {
			ok = ok && match(row.Fields, f)
		}
		at, id := key(row)
		if q.After != nil && !less(row, readmodel.Stored{ID: q.After.ID, Fields: map[string]any{"created_at": q.After.CreatedAt}}) {
			ok = false
		}
		if q.At != nil && at.After(*q.At) {
			ok = false
		}
		if !ok {
			continue
		}
		if q.Fields != nil {
			projected := map[string]any{}
			for _, name := range q.Fields {
				if v, has := row.Fields[name]; has {
					projected[name] = v
				}
			}
			row = readmodel.Stored{ID: id, Fields: projected}
		}
		out = append(out, row)
		if len(out) == q.Limit {
			break
		}
	}
	s.windows = append(s.windows, q)
	s.results = append(s.results, nil)
	read := &s.results[len(s.results)-1]
	for _, row := range out {
		*read = append(*read, row)
		if stop, err := each(row); stop || err != nil {
			return err
		}
	}
	return nil
}

func (s *fakeSource) Hydrate(ids []string, fields []string) (map[string]readmodel.Stored, error) {
	if fields != nil {
		return nil, errors.New("pagefill hydrates whole documents")
	}
	s.hydrates = append(s.hydrates, ids)
	out := map[string]readmodel.Stored{}
	for _, row := range s.rows {
		if slices.Contains(ids, row.ID) {
			out[row.ID] = row
		}
	}
	return out, nil
}

func (*fakeSource) Get(string) (readmodel.Stored, bool, error) { return readmodel.Stored{}, false, nil }
func (*fakeSource) Tombstoned(string) (bool, error)            { return false, nil }
func (*fakeSource) Photos(string) ([]any, error)               { return nil, nil }
func (*fakeSource) Subscription(time.Time) (active, paid bool, err error) {
	return false, false, nil
}

// ticks reads like the recorder's budget clock: one second per read, from zero.
type ticks struct {
	base time.Time
	n    int
}

func (c *ticks) Now() time.Time {
	at := c.base.Add(time.Duration(c.n) * time.Second)
	c.n++
	return at
}

func (c *ticks) After(time.Duration) <-chan time.Time { return make(chan time.Time) }

var epoch = time.Date(2026, 12, 15, 0, 0, 0, 0, time.UTC)

func mint(p readmodel.Position, branch string) string {
	return fmt.Sprintf("%s|%d|%s", branch, p.CreatedAt.UnixMicro(), p.ID)
}

type run struct {
	src    *fakeSource
	clk    *ticks
	budget *readmodel.Budget
	result readmodel.PageResult
	err    error
}

func request(c oracleCase) (readmodel.ListRequest, readmodel.HomeMode, *readmodel.Position) {
	p := c.Params
	r := readmodel.ListRequest{
		Owner: "synthetic-owner", Limit: p.Limit, Statuses: p.Statuses, Sources: p.Sources,
		IncludeDiscarded: p.IncludeDiscarded, Start: p.Start.time(), End: p.End.time(),
		FolderID: p.FolderID, Starred: p.Starred, Cursor: p.Cursor, Now: epoch,
	}
	var m readmodel.HomeMode
	if p.Cutoff != nil {
		m = readmodel.HomeMode{DefaultHome: true, V3Home: true, Arm: "indexed", Echo: true, Cutoff: p.Cutoff.time()}
	}
	var cur *readmodel.Position
	if p.Cursor != nil {
		parts := strings.Split(*p.Cursor, "|")
		micros, err := strconv.ParseInt(parts[1], 10, 64)
		if err != nil {
			panic(err)
		}
		cur = &readmodel.Position{CreatedAt: time.UnixMicro(micros).UTC(), ID: parts[2]}
	}
	return r, m, cur
}

func fillCase(o oracle, c oracleCase) run {
	r, m, cur := request(c)
	hidden := map[string]bool{}
	for _, id := range c.Hidden {
		hidden[id] = true
	}
	var scout func(map[string]any) bool
	if c.Params.Lean {
		scout = Scout(c.Params.IncludeRecordings, c.Params.HideHome)
	}
	mintFor := mint
	if !c.Params.Lever && c.Params.Cutoff == nil {
		mintFor = func(readmodel.Position, string) string { return "" } // conversation_list_cursor off
	}
	x := run{src: newSource(o.Datasets[c.Data]), clk: &ticks{base: epoch}}
	x.budget = &readmodel.Budget{MaxDocuments: c.Params.MaxDocs, ReadDeadline: epoch.Add(time.Duration(c.Params.Deadline) * time.Second)}
	x.result, x.err = Fill(x.src, r, m, nil, cur,
		func(f map[string]any) (bool, error) { return !hidden[idOf(f)], nil },
		scout,
		func(s readmodel.Stored) (readmodel.Row, bool, error) {
			return readmodel.Row(s.Fields), s.Fields["prep_none"] != true, nil
		},
		mintFor, x.budget, x.clk)
	return x
}

// jsonValue renders a Go filter value as the recorder encodes Python's.
func jsonValue(v any) any {
	switch v := v.(type) {
	case time.Time:
		return map[string]any{"ts": float64(v.UnixMicro())}
	case []string:
		out := make([]any, len(v))
		for i, s := range v {
			out[i] = s
		}
		return out
	}
	return v
}

func filtersOf(t *testing.T, q readmodel.Query) [][3]any {
	t.Helper()
	out := [][3]any{}
	for _, f := range q.Filters {
		out = append(out, [3]any{f.Field, f.Op, jsonValue(f.Value)})
	}
	return out
}

func pyFilters(t *testing.T, w pyWindow) [][3]any {
	t.Helper()
	out := [][3]any{}
	for _, f := range w.Filters {
		var row [3]any
		for i := range f {
			if err := json.Unmarshal(f[i], &row[i]); err != nil {
				t.Fatal(err)
			}
		}
		out = append(out, row)
	}
	return out
}

func asJSON(t *testing.T, v any) string {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

// sameShape compares everything about a window except its limit and its rows.
func sameShape(t *testing.T, label string, q readmodel.Query, w pyWindow) {
	t.Helper()
	if got, want := asJSON(t, filtersOf(t, q)), asJSON(t, pyFilters(t, w)); got != want {
		t.Errorf("%s filters: got %v, want %v", label, got, want)
	}
	if q.Offset != w.Offset {
		t.Errorf("%s offset: got %d, want %d", label, q.Offset, w.Offset)
	}
	switch {
	case (q.After == nil) != (w.After == nil):
		t.Errorf("%s after: got %v, want %v", label, q.After, w.After)
	case q.After != nil && (q.After.CreatedAt.UnixMicro() != w.After.TS || q.After.ID != w.After.ID):
		t.Errorf("%s after: got %v, want %v", label, *q.After, *w.After)
	}
	switch {
	case (q.At == nil) != (w.At == nil):
		t.Errorf("%s at: got %v, want %v", label, q.At, w.At)
	case q.At != nil && q.At.UnixMicro() != w.At.TS:
		t.Errorf("%s at: got %v, want %v", label, *q.At, w.At.TS)
	}
	if !slices.Equal(q.Fields, w.Fields) {
		t.Errorf("%s fields: got %v, want %v", label, q.Fields, w.Fields)
	}
}

func checkpointOf(t *testing.T, m map[string]any) readmodel.Checkpoint {
	t.Helper()
	c := readmodel.Checkpoint{HasMore: m["has_more"] == true}
	if v, ok := m["storage_rows"].(float64); ok {
		c.StorageRows = int(v)
	}
	if v, ok := m["hidden_rows"].(float64); ok {
		c.HiddenRows = int(v)
	}
	if v, ok := m["next_cursor"].(string); ok {
		c.NextCursor = v
	}
	if v, ok := m["home_branch"].(string); ok {
		c.Branch = v
	}
	return c
}

// isArchiveScan is the include_discarded page without a cursor: one unbounded stream in Python.
func isArchiveScan(c oracleCase) bool { return c.Params.IncludeDiscarded && c.Params.Cursor == nil }

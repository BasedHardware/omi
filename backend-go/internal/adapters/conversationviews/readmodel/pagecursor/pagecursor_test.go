package pagecursor

import (
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// The fixtures come from testdata/crosscheck.sh, which runs origin/main's Python
// (utils/conversation_page_cursor.py and the real list builders) with a synthetic secret.
// Each case is named after the golden tap it becomes once lane R's taps land.

type verdict struct {
	OK bool   `json:"ok"`
	TS string `json:"ts"`
	ID string `json:"id"`
}

type request struct {
	Owner            string   `json:"owner"`
	Statuses         []string `json:"statuses"`
	Sources          []string `json:"sources"`
	IncludeDiscarded bool     `json:"include_discarded"`
	Start            *string  `json:"start"`
	StartNaive       bool     `json:"start_naive"`
	End              *string  `json:"end"`
	EndNaive         bool     `json:"end_naive"`
	FolderID         *string  `json:"folder_id"`
	Starred          *bool    `json:"starred"`
	IndexedHome      bool     `json:"indexed_home"`
	Branch           string   `json:"branch"`
	Cutoff           *string  `json:"cutoff"`
}

type scopeCase struct {
	Name      string  `json:"name"`
	Request   request `json:"request"`
	ScopeJSON string  `json:"scope_json"`
	Scope     string  `json:"scope"`
	TS        string  `json:"ts"`
	ID        string  `json:"id"`
	Token     string  `json:"token"`
	Python    verdict `json:"python"`
}

type tokenCase struct {
	Name   string  `json:"name"`
	Token  string  `json:"token"`
	Scope  string  `json:"scope"`
	Now    int64   `json:"now"`
	Python verdict `json:"python"`
}

type pythonMinted struct {
	Secret  string      `json:"secret"`
	Issued  int64       `json:"issued"`
	Scopes  []scopeCase `json:"scopes"`
	Decodes []tokenCase `json:"decodes"`
}

// goMinted is Go-minted tokens and the verdict origin/main's decode_cursor gave each.
type goMinted struct {
	Secret string       `json:"secret"`
	Issued int64        `json:"issued"`
	Tokens []goMintCase `json:"tokens"`
}

type goMintCase struct {
	Name   string  `json:"name"`
	Token  string  `json:"token"`
	Scope  string  `json:"scope"`
	Now    int64   `json:"now"`
	TS     string  `json:"ts"`
	ID     string  `json:"id"`
	Python verdict `json:"python"`
}

func load[T any](t *testing.T, name string) T {
	t.Helper()
	raw, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatal(err)
	}
	var v T
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func stamp(t *testing.T, s string) time.Time {
	t.Helper()
	at, err := time.Parse(time.RFC3339Nano, s)
	if err != nil {
		t.Fatalf("stamp %q: %v", s, err)
	}
	return at
}

// date parses a query date as pydantic does: naive without an offset, else in its own offset.
func date(t *testing.T, s *string, naive bool) *time.Time {
	t.Helper()
	if s == nil {
		return nil
	}
	if naive {
		at, err := time.Parse("2006-01-02T15:04:05.999999999", *s)
		if err != nil {
			t.Fatal(err)
		}
		return &at
	}
	at := stamp(t, *s)
	return &at
}

func (r request) scope(t *testing.T) readmodel.ScopeDict {
	t.Helper()
	lr := readmodel.ListRequest{
		Owner: r.Owner, Statuses: r.Statuses, Sources: r.Sources, IncludeDiscarded: r.IncludeDiscarded,
		Start: date(t, r.Start, r.StartNaive), StartNaive: r.StartNaive,
		End: date(t, r.End, r.EndNaive), EndNaive: r.EndNaive,
		FolderID: r.FolderID, Starred: r.Starred,
	}
	return ListScope(lr, r.IndexedHome, r.Branch, date(t, r.Cutoff, false))
}

func checkVerdict(t *testing.T, got readmodel.Position, err error, want verdict) {
	t.Helper()
	if want.OK != (err == nil) {
		t.Fatalf("accepted = %v (err %v), Python accepted = %v", err == nil, err, want.OK)
	}
	if err != nil {
		if !errors.Is(err, ErrInvalid) {
			t.Fatalf("err = %v, want ErrInvalid", err)
		}
		return
	}
	if !got.CreatedAt.Equal(stamp(t, want.TS)) || got.ID != want.ID {
		t.Fatalf("got (%s, %q), Python (%s, %q)", got.CreatedAt.Format(time.RFC3339Nano), got.ID, want.TS, want.ID)
	}
}

// TestPythonScopes: ListScope renders the dict Python's list builders hash, byte for byte.
func TestPythonScopes(t *testing.T) {
	fx := load[pythonMinted](t, "python_minted.json")
	if len(fx.Scopes) < 11 {
		t.Fatalf("%d scope cases, want at least 11", len(fx.Scopes))
	}
	for _, c := range fx.Scopes {
		t.Run(c.Name, func(t *testing.T) {
			d := c.Request.scope(t)
			if got := dumps(d); got != c.ScopeJSON {
				t.Fatalf("scope dict\n got %s\nwant %s", got, c.ScopeJSON)
			}
			if got := Scope(d); got != c.Scope {
				t.Fatalf("Scope = %s, Python %s", got, c.Scope)
			}
		})
	}
}

// TestPythonMintedCursors: Go accepts every Python-minted scope cursor and mints the same bytes.
func TestPythonMintedCursors(t *testing.T) {
	fx := load[pythonMinted](t, "python_minted.json")
	codec := New([]byte(fx.Secret), time.Hour)
	issued := time.Unix(fx.Issued, 0)
	for _, c := range fx.Scopes {
		t.Run(c.Name, func(t *testing.T) {
			pos, err := codec.Decode(c.Token, c.Scope, issued)
			checkVerdict(t, pos, err, c.Python)
			minted, err := codec.Encode(readmodel.Position{CreatedAt: stamp(t, c.TS), ID: c.ID}, c.Scope, issued)
			if err != nil || minted != c.Token {
				t.Fatalf("Encode = %q, %v; Python minted %q", minted, err, c.Token)
			}
		})
	}
}

// TestPythonDecodeVerdicts: Go's verdict equals decode_cursor's on every edge case.
func TestPythonDecodeVerdicts(t *testing.T) {
	fx := load[pythonMinted](t, "python_minted.json")
	codec := New([]byte(fx.Secret), time.Hour)
	for _, c := range fx.Decodes {
		t.Run(c.Name, func(t *testing.T) {
			pos, err := codec.Decode(c.Token, c.Scope, time.Unix(c.Now, 0))
			checkVerdict(t, pos, err, c.Python)
		})
	}
}

// goMintPositions are the rows TestEmitGoMinted mints a cursor for under every scope.
func goMintPositions() []readmodel.Position {
	at := time.Date(2026, 12, 14, 10, 11, 12, 0, time.UTC)
	return []readmodel.Position{
		{CreatedAt: at.Add(123456789), ID: "conv-synthetic-1"},
		{CreatedAt: at, ID: "conv-whole-second"},
		{CreatedAt: at.Add(500 * time.Millisecond), ID: "conv-half-second"},
		{CreatedAt: at.Add(250 * time.Microsecond).In(time.FixedZone("", 19800)), ID: "conv-offset-zone"},
		{CreatedAt: at.Add(1), ID: `conv-é-😀 "q" \ ` + "\t\x7f"},
		{CreatedAt: at, ID: strings.Repeat("x", 1500)},
	}
}

// TestPythonAcceptsGoMinted: origin/main's decode_cursor accepted every Go-minted token in
// go_minted.json, and Go still mints those exact bytes.
func TestPythonAcceptsGoMinted(t *testing.T) {
	fx := load[goMinted](t, "go_minted.json")
	codec := New([]byte(fx.Secret), time.Hour)
	issued := time.Unix(fx.Issued, 0)
	if len(fx.Tokens) == 0 {
		t.Fatal("no Go-minted tokens")
	}
	for _, c := range fx.Tokens {
		t.Run(c.Name, func(t *testing.T) {
			pos := readmodel.Position{CreatedAt: stamp(t, c.TS), ID: c.ID}
			minted, err := codec.Encode(pos, c.Scope, issued)
			if err != nil || minted != c.Token {
				t.Fatalf("Go now mints %q, %v; Python checked %q", minted, err, c.Token)
			}
			if !c.Python.OK || !stamp(t, c.Python.TS).Equal(pos.CreatedAt) || c.Python.ID != pos.ID {
				t.Fatalf("Python verdict %+v for %+v", c.Python, pos)
			}
			got, err := codec.Decode(c.Token, c.Scope, issued)
			checkVerdict(t, got, err, c.Python)
		})
	}
}

// TestEmitGoMinted writes Go-minted tokens for crosscheck.sh to hand to Python. It runs only
// when PAGECURSOR_EMIT names the output file.
func TestEmitGoMinted(t *testing.T) {
	out := os.Getenv("PAGECURSOR_EMIT")
	if out == "" {
		t.Skip("PAGECURSOR_EMIT unset: crosscheck.sh only")
	}
	fx := load[pythonMinted](t, "python_minted.json")
	codec := New([]byte(fx.Secret), time.Hour)
	issued := time.Unix(fx.Issued, 0)
	emit := goMinted{Secret: fx.Secret, Issued: fx.Issued}
	for _, s := range fx.Scopes {
		for i, p := range goMintPositions() {
			token, err := codec.Encode(p, s.Scope, issued)
			if err != nil {
				t.Fatal(err)
			}
			emit.Tokens = append(emit.Tokens, goMintCase{
				Name: s.Name + "-go-" + string(rune('a'+i)), Token: token, Scope: s.Scope, Now: fx.Issued,
				TS: p.CreatedAt.UTC().Format(time.RFC3339Nano), ID: p.ID,
			})
		}
	}
	raw, err := json.Marshal(emit)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(out, raw, 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestNoSecret(t *testing.T) {
	codec := New(nil, time.Hour)
	if _, err := codec.Encode(readmodel.Position{ID: "c"}, "s", time.Unix(0, 0)); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("Encode without a secret: %v", err)
	}
	if _, err := codec.Decode("AAAA", "s", time.Unix(0, 0)); !errors.Is(err, ErrInvalid) {
		t.Fatalf("Decode without a secret: %v", err)
	}
}

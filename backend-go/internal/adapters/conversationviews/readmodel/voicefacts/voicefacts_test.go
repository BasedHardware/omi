package voicefacts

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// vectors is testdata/vectors.json, written by testdata/gen_vectors.py from Python's own
// suggestable_ids, pow and numpy. None of these cases is a recorded tap yet: lane R's taps
// replace them through readmodel.LoadTaps when they land.
type vectors struct {
	Secret      string      `json:"secret"`
	UID         string      `json:"uid"`
	NowUS       int64       `json:"now_us"`
	RandomSeed  uint64      `json:"random_seed"`
	WeightsSeed uint64      `json:"weights_seed"`
	Cases       []vcase     `json:"cases"`
	Weights     []string    `json:"weights"`
	PowDiffers  [][2]any    `json:"python_pow_differs"`
	Random      [][2]string `json:"random"`
}

type vcase struct {
	Name         string                     `json:"name"`
	NowUS        int64                      `json:"now_us"`
	MaxDocuments int                        `json:"max_documents"`
	RemainingS   float64                    `json:"remaining_s"`
	Docs         map[string]json.RawMessage `json:"docs"`
	Allowed      []string                   `json:"allowed"`
	Error        *string                    `json:"error"`
	Charged      int                        `json:"charged"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile("testdata/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

// typed decodes gen_vectors.py's enc() into the values docstore hands a map.
func typed(t *testing.T, raw json.RawMessage) any {
	t.Helper()
	var m map[string]json.RawMessage
	if err := json.Unmarshal(raw, &m); err != nil || len(m) != 1 {
		t.Fatalf("typed value %s: %v", raw, err)
	}
	for kind, body := range m {
		var s string
		switch kind {
		case "b":
			var b bool
			must(t, json.Unmarshal(body, &b))
			return b
		case "i":
			must(t, json.Unmarshal(body, &s))
			n, err := strconv.ParseInt(s, 10, 64)
			must(t, err)
			return n
		case "d":
			must(t, json.Unmarshal(body, &s))
			f, err := strconv.ParseFloat(s, 64)
			must(t, err)
			return f
		case "s":
			must(t, json.Unmarshal(body, &s))
			return s
		case "y":
			must(t, json.Unmarshal(body, &s))
			b, err := base64.StdEncoding.DecodeString(s)
			must(t, err)
			return b
		case "n":
			return nil
		case "r":
			var rep struct {
				Unit  string
				Count int
			}
			var pair [2]json.RawMessage
			must(t, json.Unmarshal(body, &pair))
			must(t, json.Unmarshal(pair[0], &rep.Unit))
			must(t, json.Unmarshal(pair[1], &rep.Count))
			return strings.Repeat(rep.Unit, rep.Count)
		case "ai":
			var xs []int64
			must(t, json.Unmarshal(body, &xs))
			out := make([]any, len(xs))
			for i, x := range xs {
				out[i] = x
			}
			return out
		case "ad":
			var xs []float64
			must(t, json.Unmarshal(body, &xs))
			out := make([]any, len(xs))
			for i, x := range xs {
				out[i] = x
			}
			return out
		case "a":
			var xs []json.RawMessage
			must(t, json.Unmarshal(body, &xs))
			out := make([]any, len(xs))
			for i, x := range xs {
				out[i] = typed(t, x)
			}
			return out
		case "m":
			var xs map[string]json.RawMessage
			must(t, json.Unmarshal(body, &xs))
			out := make(map[string]any, len(xs))
			for k, x := range xs {
				out[k] = typed(t, x)
			}
			return out
		}
		t.Fatalf("unknown typed kind %q", kind)
	}
	return nil
}

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

// fakeGet serves a case's documents as TenantReadTx.Get does: a fresh map per read.
func fakeGet(t *testing.T, docs map[string]json.RawMessage) getter {
	t.Helper()
	return func(path []string, dst any) (bool, error) {
		raw, ok := docs[strings.Join(path, "/")]
		if !ok {
			return false, nil
		}
		fields, isMap := typed(t, raw).(map[string]any)
		out, isPtr := dst.(*map[string]any)
		if !isMap || !isPtr {
			t.Fatalf("document %v is not a map", path)
		}
		*out = fields
		return true, nil
	}
}

func (c vcase) budget(now time.Time) *readmodel.Budget {
	return &readmodel.Budget{
		MaxDocuments: c.MaxDocuments,
		ReadDeadline: now.Add(time.Duration(c.RemainingS * float64(time.Second))),
	}
}

// TestSuggestableMatchesPython: the allowed set, the raise and the billed reads equal Python's
// on every generated case.
func TestSuggestableMatchesPython(t *testing.T) {
	v := load(t)
	if len(v.Cases) < 25 {
		t.Fatalf("%d cases, want at least 25", len(v.Cases))
	}
	codec := crypt.New(v.Secret)
	for _, c := range v.Cases {
		t.Run(c.Name, func(t *testing.T) {
			now := time.UnixMicro(c.NowUS)
			b := c.budget(now)
			got, err := suggestable(fakeGet(t, c.Docs), v.UID, codec, clock.Fixed{T: now}, b)
			switch {
			case c.Error == nil:
				if err != nil {
					t.Fatalf("error %v; Python answered %v", err, c.Allowed)
				}
				if want := slices.Sorted(slices.Values(c.Allowed)); !slices.Equal(slices.Sorted(maps.Keys(got)), want) {
					t.Fatalf("allowed %v, Python %v", slices.Sorted(maps.Keys(got)), want)
				}
			case *c.Error == "exhausted":
				if !errors.Is(err, readmodel.ErrBudgetExhausted) {
					t.Fatalf("error %v, want budget exhaustion", err)
				}
			default: // Python raised; filter_segments answers set()
				if err == nil || errors.Is(err, readmodel.ErrBudgetExhausted) {
					t.Fatalf("error %v, want a non-budget error (Python: %s)", err, *c.Error)
				}
			}
			if b.Charged != c.Charged {
				t.Fatalf("charged %d reads, Python %d", b.Charged, c.Charged)
			}
			if err != nil && !errors.Is(err, readmodel.ErrBudgetExhausted) && !strings.HasPrefix(err.Error(), "voicefacts: ") {
				t.Fatalf("error %q is not one of this package's", err)
			}
		})
	}
}

// TestNilBudgetChargesNothing: Python's read_budget=None path reads without a budget.
func TestNilBudgetChargesNothing(t *testing.T) {
	v := load(t)
	c := findCase(t, v, "allowed_recurring")
	now := time.UnixMicro(c.NowUS)
	got, err := suggestable(fakeGet(t, c.Docs), v.UID, crypt.New(v.Secret), clock.Fixed{T: now}, nil)
	if err != nil || !got["v1"] || len(got) != 1 {
		t.Fatalf("got %v, %v", got, err)
	}
}

// TestReadDeadlineIsExhaustion: a read cut off by the request's deadline is Python's
// ListReadBudgetExhausted('deadline') and charges nothing; any other read error is not.
func TestReadDeadlineIsExhaustion(t *testing.T) {
	v := load(t)
	c := findCase(t, v, "allowed_recurring")
	now := time.UnixMicro(c.NowUS)
	for _, tc := range []struct {
		name string
		err  error
		want error
	}{
		{"deadline", fmt.Errorf("get: %w", context.DeadlineExceeded), readmodel.ErrBudgetExhausted},
		{"other", errors.New("unavailable"), nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			get := fakeGet(t, c.Docs)
			failing := func(path []string, dst any) (bool, error) {
				if len(path) > 0 {
					return false, tc.err
				}
				return get(path, dst)
			}
			b := c.budget(now)
			_, err := suggestable(failing, v.UID, crypt.New(v.Secret), clock.Fixed{T: now}, b)
			if tc.want != nil && !errors.Is(err, tc.want) || tc.want == nil && (err == nil || errors.Is(err, readmodel.ErrBudgetExhausted)) {
				t.Fatalf("error %v", err)
			}
			if b.Charged != 1 {
				t.Fatalf("charged %d, want the owner read only", b.Charged)
			}
		})
	}
}

func findCase(t *testing.T, v vectors, name string) vcase {
	t.Helper()
	for _, c := range v.Cases {
		if c.Name == name {
			return c
		}
	}
	t.Fatalf("no case %q", name)
	return vcase{}
}

// TestMemoReadsOnce: later calls reuse the first answer, error included, with no more reads.
func TestMemoReadsOnce(t *testing.T) {
	v := load(t)
	c := findCase(t, v, "allowed_recurring")
	now := time.UnixMicro(c.NowUS)
	reads := 0
	get := fakeGet(t, c.Docs)
	counted := func(path []string, dst any) (bool, error) { reads++; return get(path, dst) }
	b := c.budget(now)
	f := memo(func() (map[string]bool, error) {
		return suggestable(counted, v.UID, crypt.New(v.Secret), clock.Fixed{T: now}, b)
	})
	if reads != 0 {
		t.Fatal("read before the first call")
	}
	for range 3 {
		if got, err := f(); err != nil || !got["v1"] {
			t.Fatalf("got %v, %v", got, err)
		}
	}
	if reads != 2 || b.Charged != 2 {
		t.Fatalf("reads %d, charged %d; want 2 and 2", reads, b.Charged)
	}
	failing := memo(func() (map[string]bool, error) { reads++; return nil, errIndex })
	for range 2 {
		if _, err := failing(); !errors.Is(err, errIndex) {
			t.Fatal(err)
		}
	}
	if reads != 3 {
		t.Fatalf("failing memo ran %d times", reads-2)
	}
}

// splitMix is gen_vectors.py's SplitMix: both sides draw the same profiles.
type splitMix struct{ state uint64 }

func (s *splitMix) next() uint64 {
	s.state += 0x9E3779B97F4A7C15
	z := s.state
	z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9
	z = (z ^ (z >> 27)) * 0x94D049BB133111EB
	return z ^ (z >> 31)
}

func (s *splitMix) uniform() float64 { return float64(s.next()>>11) * 0x1p-53 }

func (s *splitMix) vec() []float64 {
	v := make([]float64, dim)
	for i := range v {
		v[i] = float64(2.0*s.uniform()) - 1.0 // float64(): no fused multiply-subtract
	}
	return v
}

// TestWeightsCorrectlyRounded: exp2 is correctly rounded on every drawn decay exponent. Where
// this host's Python pow misrounds, Go keeps the correctly rounded value.
func TestWeightsCorrectlyRounded(t *testing.T) {
	v := load(t)
	now := float64(v.NowUS) / 1e6
	rng := splitMix{v.WeightsSeed}
	for i, want := range v.Weights {
		x := -(now - (now - float64(rng.uniform()*90*86400))) / halfLife
		w, err := strconv.ParseFloat(want, 64)
		must(t, err)
		if got := exp2(x); got != w {
			t.Fatalf("weight %d: exp2(%x) = %x, correctly rounded %x", i, x, got, w)
		}
	}
	if len(v.Weights) < 3000 {
		t.Fatalf("%d weights", len(v.Weights))
	}
	t.Logf("%d weights correctly rounded; this host's Python pow differs on %d", len(v.Weights), len(v.PowDiffers))
}

// TestRandomOwnerCosine: on 2,000 drawn profiles the owner cosine equals Python's sequential
// arithmetic to the bit (so nothing fused a multiply-add on this architecture) and stays
// within 1e-15 of numpy's, and the owner decision agrees with numpy's on every one.
func TestRandomOwnerCosine(t *testing.T) {
	v := load(t)
	if len(v.Random) < 2000 {
		t.Fatalf("%d random profiles, want 2000", len(v.Random))
	}
	now := float64(v.NowUS) / 1e6
	rng := splitMix{v.RandomSeed}
	worst := 0.0
	for i, want := range v.Random {
		owner := rng.vec()
		n := 1 + int(rng.next()%5)
		entries := make([]entry, n)
		for j := range entries {
			entries[j].unit = unitFloats(rng.vec())
			entries[j].at = now - float64(rng.uniform()*80*86400)
		}
		got := dot(unitFloats(vector(entries, now)), unitFloats(owner))
		numpy, err := strconv.ParseFloat(want[0], 64)
		must(t, err)
		sequential, err := strconv.ParseFloat(want[1], 64)
		must(t, err)
		if got != sequential {
			t.Fatalf("profile %d: cosine %x, Python sequential %x", i, got, sequential)
		}
		worst = max(worst, math.Abs(got-numpy))
		if math.Abs(got-numpy) > 1e-15 || (1-got > ownerDistance) != (1-numpy > ownerDistance) {
			t.Fatalf("profile %d: cosine %v, numpy %v", i, got, numpy)
		}
	}
	t.Logf("max |Go - numpy| over %d profiles: %.3e", len(v.Random), worst)
}

// TestAADMatchesPythonJSON pins _aad's ensure_ascii escapes beyond the sealed cases.
func TestAADMatchesPythonJSON(t *testing.T) {
	// json.dumps(['speaker-recurring-voice', 1, 'u"\\', 'a\x7f\x01é\U0001f600\n'], separators=(',', ':'))
	want := `["speaker-recurring-voice",1,"u\"\\","a\u007f\u0001\u00e9\ud83d\ude00\n"]`
	if got := string(aad("u\"\\", "a\x7f\x01é\U0001f600\n")); got != want {
		t.Fatalf("aad %s, want %s", got, want)
	}
}

// emulatorLive is a docstore.Live that never ends.
type emulatorLive struct{ owner string }

func (l emulatorLive) Err() error     { return nil }
func (l emulatorLive) Tenant() string { return l.owner }

// TestNewOnEmulator: New reads through TenantReadTx at the paths Python reads, charges only
// existing documents, and answers Python's set.
func TestNewOnEmulator(t *testing.T) {
	v := load(t)
	c := findCase(t, v, "budget_charge_counts_existing_only")
	bench := docstoretest.Open(t)
	for path, raw := range c.Docs {
		full := "users/" + v.UID
		if path != "" {
			full += "/" + path
		}
		if _, err := bench.Raw.Doc(full).Set(t.Context(), typed(t, raw)); err != nil {
			t.Fatal(err)
		}
	}
	now := time.UnixMicro(c.NowUS)
	b := c.budget(now)
	var got map[string]bool
	err := bench.Store.ReadTenant(t.Context(), emulatorLive{v.UID}, func(tx docstore.TenantReadTx) error {
		f := New(tx, v.UID, crypt.New(v.Secret), clock.Fixed{T: now}, b)
		var err error
		got, err = f()
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	if want := c.Allowed; !slices.Equal(slices.Sorted(maps.Keys(got)), want) || b.Charged != c.Charged {
		t.Fatalf("allowed %v charged %d; Python %v charged %d", slices.Sorted(maps.Keys(got)), b.Charged, want, c.Charged)
	}
}

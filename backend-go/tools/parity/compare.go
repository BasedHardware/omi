package main

import (
	"encoding/json"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
)

// The closed set of difference kinds a failure line can carry.
const (
	kindMissing          = "missing"
	kindExtra            = "extra"
	kindValue            = "value"
	kindType             = "type"
	kindStatus           = "status"
	kindEffectMissing    = "effect_missing"
	kindEffectDuplicated = "effect_duplicated"
	kindEffectOrder      = "effect_order"
	kindCostReads        = "cost_reads"
	kindCostWrites       = "cost_writes"
	kindCostLLM          = "cost_llm"
)

// costAllowance is how far a Go operation count may exceed Python's: the 5% that
// cmd/batchcompare -require-firestore-budget uses. On a single request's small counts it
// means "not more than Python".
const costAllowance = 1.05

// difference is one place where Go did not do what Python did.
type difference struct {
	Pointer string `json:"pointer"`
	Kind    string `json:"kind"`
	Want    string `json:"want,omitempty"`
	Got     string `json:"got,omitempty"`
}

func (d difference) cost() bool { return strings.HasPrefix(d.Kind, "cost_") }

// comparison accumulates differences and counts the leaf comparisons made, so a report can
// say how much work stood behind a pass.
type comparison struct {
	differences []difference
	leaves      int
}

func (c *comparison) add(pointer, kind string, want, got any) {
	c.differences = append(c.differences, difference{Pointer: pointer, Kind: kind, Want: show(want), Got: show(got)})
}

// show renders a value for the failure report, shortened. Every corpus value is synthetic.
func show(value any) string {
	if value == nil {
		return ""
	}
	data, err := json.Marshal(value)
	if err != nil {
		return fmt.Sprint(value)
	}
	if len(data) > 160 {
		return string(data[:160]) + "…"
	}
	return string(data)
}

func escapePointer(key string) string {
	return strings.ReplaceAll(strings.ReplaceAll(key, "~", "~0"), "/", "~1")
}

func (one *caseFile) compare(got *outcome, goWindow window) (*comparison, error) {
	want := one.Then
	if slices.Contains(one.Normalize, ruleAccessTokenDigest) {
		if one.ExpectGo != nil {
			return nil, fmt.Errorf("access-token-digest requires the Python recording as the expectation")
		}
		var err error
		got, err = redactAccessToken(want, got)
		if err != nil {
			return nil, err
		}
	} else if one.ExpectGo != nil {
		want = one.ExpectGo
	}
	return one.compareRecorded(want, got, goWindow)
}

func (one *caseFile) compareRecorded(want, got *outcome, goWindow window) (*comparison, error) {
	want, got, err := one.normalize(want, got, goWindow)
	if err != nil {
		return nil, err
	}
	if len(one.GoOnlyHeaders) > 0 {
		if want.Headers == nil {
			want.Headers = map[string]string{}
		}
		for name, value := range one.GoOnlyHeaders {
			lower := strings.ToLower(name)
			if _, exists := want.Headers[lower]; exists {
				return nil, fmt.Errorf("go_only_headers overlaps expected header %q", lower)
			}
			want.Headers[lower] = value
		}
	}
	if slices.Contains(one.Rules, "D1") {
		got.Cost.Reads -= got.Cost.FenceReads
	}
	return compareOutcome(want, got), nil
}

// compareOutcome compares everything a case observes: response, changed documents, ordered
// effects and cost. want is Python's (or the integrator's expect_go); got is Go's.
func compareOutcome(want, got *outcome) *comparison {
	c := &comparison{}
	c.leaves++
	if want.Status != got.Status {
		c.add("/status", kindStatus, want.Status, got.Status)
	}
	c.value("/headers", stringMap(want.Headers), stringMap(got.Headers))
	c.value("/body", want.Body, got.Body)
	c.documents(want.FirestoreAfter, got.FirestoreAfter)
	c.object("/redis_after", want.RedisAfter, got.RedisAfter)
	c.effects(want.Effects, got.Effects)
	c.costs(want.Cost, got.Cost)
	return c
}

func stringMap(m map[string]string) map[string]any {
	out := make(map[string]any, len(m))
	for key, value := range m {
		out[key] = value
	}
	return out
}

// value compares two JSON values. A missing key and a null value are different things.
func (c *comparison) value(pointer string, want, got any) {
	switch w := want.(type) {
	case map[string]any:
		g, ok := got.(map[string]any)
		if !ok {
			c.leaves++
			c.add(pointer, kindType, want, got)
			return
		}
		c.object(pointer, w, g)
	case []any:
		g, ok := got.([]any)
		if !ok {
			c.leaves++
			c.add(pointer, kindType, want, got)
			return
		}
		for i := range max(len(w), len(g)) {
			at := pointer + "/" + strconv.Itoa(i)
			switch {
			case i >= len(g):
				c.leaves++
				c.add(at, kindMissing, w[i], nil)
			case i >= len(w):
				c.leaves++
				c.add(at, kindExtra, nil, g[i])
			default:
				c.value(at, w[i], g[i])
			}
		}
	default:
		c.leaves++
		if kind := scalarDifference(want, got); kind != "" {
			c.add(pointer, kind, want, got)
		}
	}
}

func (c *comparison) object(pointer string, want, got map[string]any) {
	keys := make([]string, 0, len(want)+len(got))
	for key := range want {
		keys = append(keys, key)
	}
	for key := range got {
		if _, shared := want[key]; !shared {
			keys = append(keys, key)
		}
	}
	sort.Strings(keys)
	for _, key := range keys {
		at := pointer + "/" + escapePointer(key)
		w, inWant := want[key]
		g, inGot := got[key]
		switch {
		case !inGot:
			c.leaves++
			c.add(at, kindMissing, w, nil)
		case !inWant:
			c.leaves++
			c.add(at, kindExtra, nil, g)
		default:
			c.value(at, w, g)
		}
	}
}

// scalarDifference returns "" when two scalars are equal, kindType when they are different
// JSON types, and kindValue otherwise. Numbers compare by value.
func scalarDifference(want, got any) string {
	wn, wIsNumber := number(want)
	gn, gIsNumber := number(got)
	if wIsNumber || gIsNumber {
		if wIsNumber != gIsNumber {
			return kindType
		}
		if wn != gn {
			return kindValue
		}
		return ""
	}
	if jsonType(want) != jsonType(got) {
		return kindType
	}
	if want != got {
		return kindValue
	}
	return ""
}

func number(value any) (float64, bool) {
	switch n := value.(type) {
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	case float64:
		return n, true
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	}
	return 0, false
}

func jsonType(value any) string {
	switch value.(type) {
	case nil:
		return "null"
	case bool:
		return "bool"
	case string:
		return "string"
	case map[string]any:
		return "object"
	case []any:
		return "array"
	}
	return "number"
}

// documents compares the changed documents. A null entry is a deletion.
func (c *comparison) documents(want, got map[string]any) {
	paths := map[string]bool{}
	for path := range want {
		paths[path] = true
	}
	for path := range got {
		paths[path] = true
	}
	sorted := make([]string, 0, len(paths))
	for path := range paths {
		sorted = append(sorted, path)
	}
	sort.Strings(sorted)
	for _, path := range sorted {
		at := "/firestore_after/" + escapePointer(path)
		w, inWant := want[path]
		g, inGot := got[path]
		switch {
		case !inGot:
			c.leaves++
			c.add(at, kindMissing, w, nil)
		case !inWant:
			c.leaves++
			c.add(at, kindExtra, nil, g)
		case w == nil || g == nil:
			c.leaves++
			if w != nil || g != nil {
				c.add(at, kindValue, w, g)
			}
		default:
			c.value(at, w, g)
		}
	}
}

// effects compares outbound calls as a multiset first, then by order.
func (c *comparison) effects(want, got []effect) {
	key := func(e effect) string { return e.Lane + " " + e.Method + " " + e.Path + " " + e.BodySHA256 }
	wantCount, gotCount := map[string]int{}, map[string]int{}
	var keys []string
	for _, e := range want {
		if wantCount[key(e)] == 0 {
			keys = append(keys, key(e))
		}
		wantCount[key(e)]++
	}
	for _, e := range got {
		if wantCount[key(e)] == 0 && gotCount[key(e)] == 0 {
			keys = append(keys, key(e))
		}
		gotCount[key(e)]++
	}
	same := true
	for _, k := range keys {
		c.leaves++
		w, g := wantCount[k], gotCount[k]
		switch {
		case g < w:
			same = false
			c.add("/effects", kindEffectMissing, k, g)
		case g > w && w > 0:
			same = false
			c.add("/effects", kindEffectDuplicated, k, g)
		case g > w:
			same = false
			c.add("/effects", kindExtra, nil, k)
		}
	}
	if !same {
		return
	}
	for i := range want {
		if key(want[i]) != key(got[i]) {
			c.add("/effects/"+strconv.Itoa(i), kindEffectOrder, key(want[i]), key(got[i]))
			return
		}
	}
}

// costs fails a case when Go spends more than Python did.
func (c *comparison) costs(want, got cost) {
	over := func(w, g int64) bool { return float64(g) > float64(w)*costAllowance }
	c.leaves += 4
	if over(want.Reads, got.Reads) {
		c.add("/cost/firestore_reads", kindCostReads, want.Reads, got.Reads)
	}
	if over(want.Writes, got.Writes) {
		c.add("/cost/firestore_writes", kindCostWrites, want.Writes, got.Writes)
	}
	if over(want.Deletes, got.Deletes) {
		c.add("/cost/firestore_deletes", kindCostWrites, want.Deletes, got.Deletes)
	}
	if got.LLMPromptBytes > want.LLMPromptBytes {
		c.add("/cost/llm_prompt_bytes", kindCostLLM, want.LLMPromptBytes, got.LLMPromptBytes)
	}
	lanes := make([]string, 0, len(got.LLMCalls))
	for lane := range got.LLMCalls {
		lanes = append(lanes, lane)
	}
	sort.Strings(lanes)
	for _, lane := range lanes {
		c.leaves++
		if got.LLMCalls[lane] > want.LLMCalls[lane] {
			c.add("/cost/llm_calls/"+escapePointer(lane), kindCostLLM, want.LLMCalls[lane], got.LLMCalls[lane])
		}
	}
}

package main

import (
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"sort"
	"strings"
	"time"
)

// The closed list of normalization rules. parity/normalize.json describes each one; a case
// may name only these. Every rule checks evidence on the side it excuses before it changes
// anything, and none treats null and absent as equal.
const (
	ruleServerTime         = "server-timestamp-in-window"
	ruleSetOrder           = "set-order"
	ruleGeneratedID        = "generated-id"
	ruleValidationMessage  = "validation-message"
	rulePrivacyMemoVersion = "privacy-memo-version"
	ruleAccessTokenDigest  = "access-token-digest"
)

type ruleFile struct {
	Version int                        `json:"version"`
	Rules   map[string]json.RawMessage `json:"rules"`
}

// checkRules reads parity/normalize.json and requires it to list exactly the rules this
// runner implements: a rule nobody implements would excuse nothing, silently.
func checkRules(t tree) error {
	data, err := os.ReadFile(t.goPath("parity/normalize.json"))
	if err != nil {
		return err
	}
	var file ruleFile
	if err = json.Unmarshal(data, &file); err != nil {
		return fmt.Errorf("parity/normalize.json: %w", err)
	}
	known := map[string]bool{ruleServerTime: true, ruleGeneratedID: true, ruleSetOrder: true, ruleValidationMessage: true, rulePrivacyMemoVersion: true, ruleAccessTokenDigest: true, rulePhoneSealedFields: true}
	for name := range file.Rules {
		if !known[name] {
			return fmt.Errorf("parity/normalize.json names rule %q, which tools/parity does not implement", name)
		}
	}
	for name := range known {
		if _, listed := file.Rules[name]; !listed {
			return fmt.Errorf("parity/normalize.json does not describe rule %q", name)
		}
	}
	return nil
}

// window is the real time one side spent executing a case, with slack for clock reads.
type window struct{ from, to time.Time }

func (w window) holds(at time.Time) bool {
	return !at.Before(w.from.Add(-2*time.Second)) && !at.After(w.to.Add(2*time.Second))
}

// normalize applies a case's named rules to Go's observation (and, for rules that drop
// wording from both sides, to a copy of Python's). It returns the outcomes to compare.
func (c *caseFile) normalize(want, got *outcome, goWindow window) (*outcome, *outcome, error) {
	want, got = cloneOutcome(want), cloneOutcome(got)
	for _, name := range c.Normalize {
		switch name {
		case ruleServerTime:
			got.Body = maskServerTime(got.Body, goWindow)
			for path, doc := range got.FirestoreAfter {
				got.FirestoreAfter[path] = maskServerTime(doc, goWindow)
			}
		case ruleValidationMessage:
			if want.Status == 422 && got.Status == 422 {
				want.Body, got.Body = dropValidationWording(want.Body), dropValidationWording(got.Body)
			}
		case ruleSetOrder:
			if len(c.SetOrderPaths) == 0 {
				return nil, nil, fmt.Errorf("set-order requires set_order_paths")
			}
			for _, path := range c.SetOrderPaths {
				if !strings.HasPrefix(path, "/body") || (path != "/body" && !strings.HasPrefix(path, "/body/")) {
					return nil, nil, fmt.Errorf("set_order_paths must name arrays under /body: %q", path)
				}
				parts := strings.Split(strings.TrimPrefix(path, "/"), "/")
				sortAt(want.Body, parts[1:])
				sortAt(got.Body, parts[1:])
			}
		case ruleGeneratedID:
			alignGeneratedIDs(want, got)
		case rulePrivacyMemoVersion:
			if err := c.alignPrivacyMemoVersion(want, got); err != nil {
				return nil, nil, err
			}
		case rulePhoneSealedFields:
			if err := describePhoneSealedFields(c, want, got); err != nil {
				return nil, nil, err
			}
		case ruleAccessTokenDigest:
			// The recorder and compare prepare these values before normalization.
		default:
			return nil, nil, fmt.Errorf("normalize names %q, which is not a rule in parity/normalize.json", name)
		}
	}
	return want, got, nil
}

// A wildcard matches array indices or object keys. Missing paths and non-arrays
// stay intact so the comparator still reports missing fields and type changes.
func sortAt(node any, parts []string) {
	if len(parts) == 0 {
		if array, ok := node.([]any); ok {
			sort.SliceStable(array, func(i, j int) bool {
				return sortKey(array[i]) < sortKey(array[j])
			})
		}
		return
	}
	switch value := node.(type) {
	case map[string]any:
		if parts[0] == "*" {
			for _, child := range value {
				sortAt(child, parts[1:])
			}
		} else {
			key := strings.ReplaceAll(strings.ReplaceAll(parts[0], "~1", "/"), "~0", "~")
			sortAt(value[key], parts[1:])
		}
	case []any:
		for i, child := range value {
			if parts[0] == "*" || parts[0] == fmt.Sprint(i) {
				sortAt(child, parts[1:])
			}
		}
	}
}

func sortKey(value any) string {
	data, err := json.Marshal(value)
	if err != nil {
		return fmt.Sprint(value)
	}
	return string(data)
}

func cloneOutcome(o *outcome) *outcome {
	data, err := json.Marshal(o)
	if err != nil {
		return o
	}
	var out outcome
	if err := decodeJSON(data, &out); err != nil {
		return o
	}
	return &out
}

var isoTime = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$`)

// maskServerTime replaces every instant inside the side's own execution window with one
// sentinel. The clock is fixed at given.clock, far from the real time, so only the store's
// server timestamp or a wall-clock read can land in the window. The recorder does the same
// to Python's side (testing/port_goldens/app.py).
func maskServerTime(value any, w window) any {
	switch v := value.(type) {
	case map[string]any:
		if stamp, ok := v["timestampValue"].(string); ok && len(v) == 1 {
			if at, err := time.Parse(time.RFC3339Nano, stamp); err == nil && w.holds(at) {
				return map[string]any{"timestampValue": serverTime}
			}
			return v
		}
		out := make(map[string]any, len(v))
		for key, child := range v {
			out[key] = maskServerTime(child, w)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, child := range v {
			out[i] = maskServerTime(child, w)
		}
		return out
	case string:
		if isoTime.MatchString(v) {
			if at, err := time.Parse(time.RFC3339Nano, v); err == nil && w.holds(at) {
				return serverTime
			}
		}
	case json.Number:
		if seconds, err := v.Float64(); err == nil {
			if w.holds(time.Unix(0, int64(seconds*1e9))) || w.holds(time.UnixMilli(int64(seconds))) {
				return serverTime
			}
		}
	}
	return value
}

// dropValidationWording keeps what a 422 means (loc and type of each error) and drops how
// the framework words it (msg) and what it echoes back (input, ctx, url).
func dropValidationWording(body any) any {
	object, ok := body.(map[string]any)
	if !ok {
		return body
	}
	items, ok := object["detail"].([]any)
	if !ok {
		return body
	}
	kept := make([]any, 0, len(items))
	for _, item := range items {
		fields, ok := item.(map[string]any)
		if !ok || fields["loc"] == nil || fields["type"] == nil {
			return body
		}
		kept = append(kept, map[string]any{"loc": fields["loc"], "type": fields["type"]})
	}
	object["detail"] = kept
	return object
}

var generatedID = regexp.MustCompile(`[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}|\b[0-9a-f]{32}\b`)

// alignGeneratedIDs rewrites Go's generated ids to Python's where the two sides agree on
// where an id goes. An id is a version 4 UUID or lowercase 32-hex token. A Go id is bound to the Python id found at
// the same place in the response body, then in documents whose paths already match; a
// document pair left over in the same collection binds the ids in its path. A binding is
// one to one, so two Go ids can never both become one Python id, and anything unbound stays
// different.
func alignGeneratedIDs(want, got *outcome) {
	bind := map[string]string{}
	taken := map[string]bool{}
	pair := func(w, g string) {
		wIDs, gIDs := generatedID.FindAllString(w, -1), generatedID.FindAllString(g, -1)
		if len(wIDs) != len(gIDs) {
			return
		}
		for i := range gIDs {
			if _, bound := bind[gIDs[i]]; !bound && !taken[wIDs[i]] && len(wIDs[i]) == len(gIDs[i]) {
				bind[gIDs[i]], taken[wIDs[i]] = wIDs[i], true
			}
		}
	}
	walkPairs(want.Body, got.Body, pair)
	rewrite := func() {
		got.Body = replaceIDs(got.Body, bind)
		docs := make(map[string]any, len(got.FirestoreAfter))
		for path, doc := range got.FirestoreAfter {
			docs[replaceText(path, bind)] = replaceIDs(doc, bind)
		}
		got.FirestoreAfter = docs
	}
	rewrite()
	for path, doc := range want.FirestoreAfter {
		if other, shared := got.FirestoreAfter[path]; shared {
			walkPairs(doc, other, pair)
		}
	}
	rewrite()
	for _, w := range unmatched(want.FirestoreAfter, got.FirestoreAfter) {
		for _, g := range unmatched(got.FirestoreAfter, want.FirestoreAfter) {
			if generatedID.ReplaceAllString(w, "*") == generatedID.ReplaceAllString(g, "*") {
				pair(w, g)
				walkPairs(want.FirestoreAfter[w], got.FirestoreAfter[g], pair)
			}
		}
	}
	rewrite()
}

func unmatched(in, other map[string]any) []string {
	var paths []string
	for path := range in {
		if _, shared := other[path]; !shared {
			paths = append(paths, path)
		}
	}
	sort.Strings(paths)
	return paths
}

// walkPairs calls fn for every pair of strings at the same place in two JSON values.
func walkPairs(want, got any, fn func(w, g string)) {
	switch w := want.(type) {
	case string:
		if g, ok := got.(string); ok {
			fn(w, g)
		}
	case map[string]any:
		if g, ok := got.(map[string]any); ok {
			// Sorted, so which id binds first never depends on map order.
			keys := make([]string, 0, len(w))
			for key := range w {
				keys = append(keys, key)
			}
			sort.Strings(keys)
			for _, key := range keys {
				walkPairs(w[key], g[key], fn)
			}
		}
	case []any:
		if g, ok := got.([]any); ok {
			for i := range min(len(w), len(g)) {
				walkPairs(w[i], g[i], fn)
			}
		}
	}
}

func replaceText(text string, bind map[string]string) string {
	if len(bind) == 0 {
		return text
	}
	return generatedID.ReplaceAllStringFunc(text, func(id string) string {
		if to, bound := bind[id]; bound {
			return to
		}
		return id
	})
}

func replaceIDs(value any, bind map[string]string) any {
	switch v := value.(type) {
	case string:
		return replaceText(v, bind)
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, child := range v {
			out[replaceText(key, bind)] = replaceIDs(child, bind)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, child := range v {
			out[i] = replaceIDs(child, bind)
		}
		return out
	}
	return value
}

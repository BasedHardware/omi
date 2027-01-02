package apiddiff

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
	"regexp"
	"strings"
	"time"
)

// Snapshot is the stored state after a request. Firestore maps a document path to its REST
// form and Redis an observed key to its value, or null.
type Snapshot struct {
	Firestore map[string]any
	Redis     map[string]any
}

// Window is the real time one run took.
type Window struct{ From, To time.Time }

// Observation is one server's answer to a case and what it left behind.
type Observation struct {
	Response Response
	Window   Window
	State    Snapshot
	// Commits counts the applied commits that wrote any of the case's atomic documents.
	Commits int
	// Landed reports that the deletion marker was written during the request.
	Landed bool
}

// Expectation is what a case checks beyond equality.
type Expectation struct {
	// PythonStatus proves the case reached the behavior it names: two servers that both
	// answer 401 also agree.
	PythonStatus int `json:"python_status"`
	// Atomic lists the documents one logical mutation writes. A last segment of * matches any id.
	Atomic []string `json:"atomic"`
	// Volatile lists difference pointers whose values may differ while their types agree. A
	// segment of * matches any one segment.
	Volatile []string `json:"volatile"`
}

// CompareShared compares two runs of one case that started from the same state.
func (e Expectation) CompareShared(python, goSide Observation) []string {
	diffs := e.status(python.Response)
	a, b := python.Window.response(python.Response), goSide.Window.response(goSide.Response)
	diffs = append(diffs, e.stable(Compare(a, b))...)
	diffs = append(diffs, e.stable(diffState(python, goSide))...)
	if len(e.Atomic) > 0 {
		if goSide.Commits == 0 {
			diffs = append(diffs, "atomic: go committed none of these documents")
		}
		if goSide.Commits > 1 {
			diffs = append(diffs, fmt.Sprintf("atomic: %d vs %d commits", python.Commits, goSide.Commits))
		}
	}
	return diffs
}

// CheckDeletion holds Go to the account deletion contract when the marker lands after admission.
// Python is not the reference here: several of its reads check the marker only on admission.
// want is the seeded state with the marker.
func (e Expectation) CheckDeletion(want Snapshot, python, goSide Observation) []string {
	diffs := e.status(python.Response)
	switch {
	case python.Response.Error != "" || goSide.Response.Error != "":
		return append(diffs, "request_error")
	case !goSide.Landed:
		return append(diffs, "deletion: go never read the marker")
	case !refusesDeletion(goSide.Response):
		diffs = append(diffs, fmt.Sprintf("deletion: go answered %d after the marker landed", goSide.Response.Status))
	}
	return append(diffs, diffState(Observation{State: want}, goSide)...)
}

// refusesDeletion accepts the gate's 403, and its retryable 503 for a store that refused while the
// gate still had the marker's absence cached. Any other failure is not a refusal.
func refusesDeletion(r Response) bool {
	return r.Status == 403 || r.Status == 503 && bytes.Contains(r.Body, []byte(`"account_deletion_state_unavailable"`))
}

// CheckFault judges a Go run in which one commit failed. The atomic documents must be as they
// were before the request or as the successful run left them.
func (e Expectation) CheckFault(name string, before Snapshot, full, got Observation) []string {
	if got.Response.Error != "" {
		return []string{name + ": request_error"}
	}
	was := Observation{State: e.only(before)}
	full.State, got.State = e.only(full.State), e.only(got.State)
	if len(e.stable(diffState(was, full))) == 0 {
		return []string{name + ": the successful run changed nothing"}
	}
	untouched := e.stable(diffState(was, got))
	switch {
	case len(untouched) == 0 && got.Response.Status < 400:
		return []string{fmt.Sprintf("%s: go answered %d and lost the write", name, got.Response.Status)}
	case len(untouched) == 0 || len(e.stable(diffState(full, got))) == 0:
		return nil
	}
	for i, diff := range untouched {
		untouched[i] = name + ": partial " + diff
	}
	return untouched
}

func (e Expectation) status(python Response) []string {
	if python.Error == "" && python.Status != e.PythonStatus {
		return []string{fmt.Sprintf("python_status: want %d, got %d", e.PythonStatus, python.Status)}
	}
	return nil
}

func (e Expectation) only(s Snapshot) Snapshot {
	out := Snapshot{Firestore: map[string]any{}}
	for path, doc := range s.Firestore {
		if MatchesAny(e.Atomic, path) {
			out.Firestore[path] = doc
		}
	}
	return out
}

// stable drops the value differences the case declares volatile. A list cut off at its limit
// keeps a marker, so dropping entries never turns an unfinished comparison into a match.
func (e Expectation) stable(diffs []string) []string {
	var out []string
	for _, diff := range diffs {
		pointer, kinds, ok := strings.CutLast(diff, ": ")
		if ok && strings.HasSuffix(kinds, " value") && MatchesAny(e.Volatile, pointer) {
			continue
		}
		out = append(out, diff)
	}
	if len(out) < len(diffs) && len(diffs) >= maxDifferences {
		out = append(out, "too_many_differences")
	}
	return out
}

// MatchesAny reports whether a slash-separated path fits a pattern whose * segments match any
// one segment.
func MatchesAny(patterns []string, path string) bool {
	parts := strings.Split(path, "/")
next:
	for _, pattern := range patterns {
		want := strings.Split(pattern, "/")
		if len(want) != len(parts) {
			continue
		}
		for i := range want {
			if want[i] != "*" && want[i] != parts[i] {
				continue next
			}
		}
		return true
	}
	return false
}

func diffState(a, b Observation) []string {
	var diffs []string
	walk(&diffs, "state/firestore", a.Window.mask(a.State.Firestore), b.Window.mask(b.State.Firestore))
	walk(&diffs, "state/redis", a.Window.mask(a.State.Redis), b.Window.mask(alignTTL(a.State.Redis, b.State.Redis)))
	return diffs
}

// TTLField holds a Redis key's remaining seconds in a snapshot, -1 for a key that never expires.
const TTLField = "ttl"

// alignTTL reads an expiry within five seconds of the other run's as equal: the two runs read
// their keys at different moments.
func alignTTL(a, b map[string]any) map[string]any {
	out := maps.Clone(b)
	for key, entry := range b {
		x, okX := a[key].(map[string]any)
		y, okY := entry.(map[string]any)
		if !okX || !okY {
			continue
		}
		before, okA := x[TTLField].(int64)
		after, okB := y[TTLField].(int64)
		if okA && okB && before >= 0 && after >= 0 && max(before-after, after-before) <= 5 {
			y = maps.Clone(y)
			y[TTLField] = before
			out[key] = y
		}
	}
	return out
}

func (w Window) response(r Response) Response {
	if !isJSON(r.Media) {
		return r
	}
	if v, ok := decode(r.Body); ok {
		if body, err := json.Marshal(w.mask(v)); err == nil {
			r.Body = body
		}
	}
	return r
}

var (
	isoTime = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$`)
	digit   = regexp.MustCompile(`\d`)
)

// mask replaces each instant the run itself produced. A time outside the window, such as a
// seeded one left unchanged, stays and differs. An ISO string keeps its precision and offset
// form. A timestampValue does not, as the emulator trims its zeros.
func (w Window) mask(v any) any {
	switch x := v.(type) {
	case map[string]any:
		if x == nil {
			return map[string]any{}
		}
		out := make(map[string]any, len(x))
		for k, e := range x {
			if s, ok := e.(string); ok && k == "timestampValue" && w.produced(s) {
				out[k] = "<request-time>"
				continue
			}
			out[k] = w.mask(e)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = w.mask(e)
		}
		return out
	case string:
		if w.produced(x) {
			return digit.ReplaceAllString(x, "0")
		}
	}
	return v
}

func (w Window) produced(s string) bool {
	if w.From.IsZero() || !isoTime.MatchString(s) {
		return false
	}
	at, err := time.Parse(time.RFC3339Nano, s)
	return err == nil && !at.Before(w.From.Truncate(time.Second)) && !at.After(w.To)
}

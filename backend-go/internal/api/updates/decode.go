package updates

import (
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// query reads query parameters the way FastAPI does for a scalar: the last value wins.
type query struct {
	in     apix.Input
	issues []queryIssue
}

// queryIssue includes the constraint metadata returned by FastAPI.
type queryIssue struct {
	Type    string         `json:"type"`
	Loc     []any          `json:"loc"`
	Msg     string         `json:"msg"`
	Input   any            `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}

func (q *query) last(name string) (string, bool) {
	values := q.in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

// required reads a parameter that must be present.
func (q *query) required(name string) string {
	value, ok := q.last(name)
	if !ok {
		q.issues = append(q.issues, queryIssue{Type: "missing", Loc: []any{"query", name}, Msg: "Field required"})
	}
	return value
}

// optional reads a parameter that may be absent.
func (q *query) optional(name string) string {
	value, _ := q.last(name)
	return value
}

// oneOf reads a parameter that must be one of a closed set. The set is exact: Python's
// pattern ^(a|b)$ also lets "a\n" through, because "$" matches before a final newline, and
// then treats it as a value outside the set; here it is refused (departure U11).
func (q *query) oneOf(name, fallback string, allowed ...string) string {
	value, ok := q.last(name)
	if !ok {
		return fallback
	}
	if slices.Contains(allowed, value) {
		return value
	}
	pattern := "^(" + strings.Join(allowed, "|") + ")$"
	q.issues = append(q.issues, queryIssue{
		Type: "string_pattern_mismatch", Loc: []any{"query", name},
		Msg: "String should match pattern '" + pattern + "'", Input: value,
		Context: map[string]any{"pattern": pattern},
	})
	return fallback
}

// build reads an optional non-negative integer.
func (q *query) build(name string) *int64 {
	value, ok := q.last(name)
	if !ok {
		return nil
	}
	n, err := strconv.ParseInt(strings.TrimSpace(value), 10, 64)
	if err != nil {
		q.issues = append(q.issues, queryIssue{
			Type: "int_parsing", Loc: []any{"query", name},
			Msg: "Input should be a valid integer, unable to parse string as an integer", Input: value,
		})
		return nil
	}
	if n < 0 {
		q.issues = append(q.issues, queryIssue{
			Type: "greater_than_equal", Loc: []any{"query", name}, Msg: "Input should be greater than or equal to 0", Input: value,
			Context: map[string]any{"ge": 0},
		})
		return nil
	}
	return &n
}

func (q *query) refused() *apix.Error {
	if len(q.issues) == 0 {
		return nil
	}
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: q.issues}
}

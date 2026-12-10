package actionitems

import (
	"bytes"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// query reads query parameters the way FastAPI does for scalar parameters: the last value
// wins, an absent parameter takes its default, and every problem is collected.
type query struct {
	in     apix.Input
	issues []apix.Issue
}

func (q *query) fail(name, kind string, input any) {
	q.issues = append(q.issues, apix.Issue{Type: kind, Loc: []any{"query", name}, Input: input})
}

func (q *query) last(name string) (string, bool) {
	values := q.in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

func (q *query) integer(name string, fallback, minValue, maxValue int) int {
	raw, present := q.last(name)
	if !present {
		return fallback
	}
	n, err := strconv.Atoi(strings.TrimSpace(raw))
	switch {
	case err != nil:
		q.fail(name, rules.TypeInt, raw)
	case n < minValue:
		q.fail(name, rules.TypeMin, raw)
	case n > maxValue:
		q.fail(name, rules.TypeMax, raw)
	}
	return n
}

// flag reads an optional boolean in the spellings the Python contract accepts.
func (q *query) flag(name string) *bool {
	raw, present := q.last(name)
	if !present {
		return nil
	}
	var value bool
	switch strings.ToLower(raw) {
	case "1", "true", "t", "yes", "y", "on":
		value = true
	case "0", "false", "f", "no", "n", "off":
	default:
		q.fail(name, rules.TypeBool, raw)
		return nil
	}
	return &value
}

// instant reads an optional instant; one without an offset is UTC
// (backend/routers/action_items.py:432-436).
func (q *query) instant(name string) *time.Time {
	raw, present := q.last(name)
	if !present {
		return nil
	}
	t, ok := rules.ParseInstant(raw)
	if !ok {
		q.fail(name, rules.TypeDatetime, raw)
		return nil
	}
	return &t
}

func (q *query) text(name string) *string {
	raw, present := q.last(name)
	if !present {
		return nil
	}
	return &raw
}

func (q *query) refusal() *apix.Error {
	if len(q.issues) == 0 {
		return nil
	}
	return apix.Invalid(q.issues...)
}

// invalidBody turns the rules' violations into FastAPI's 422. A body that is empty is
// "missing"; one that is not JSON is located at the byte where decoding stopped.
func invalidBody(data []byte, violations []rules.Violation) *apix.Error {
	if len(bytes.TrimSpace(data)) == 0 {
		return apix.Invalid(apix.Issue{Type: rules.TypeMissing, Loc: []any{"body"}})
	}
	issues := make([]apix.Issue, 0, len(violations))
	for _, v := range violations {
		if v.Type == rules.TypeJSONInvalid {
			return apix.BadJSON(jsonErrorOffset(data))
		}
		loc := make([]any, 0, len(v.Loc)+1)
		loc = append(loc, "body")
		for _, segment := range v.Loc {
			if index, err := strconv.Atoi(segment); err == nil {
				loc = append(loc, index)
				continue
			}
			loc = append(loc, segment)
		}
		issues = append(issues, apix.Issue{Type: v.Type, Loc: loc})
	}
	return apix.Invalid(issues...)
}

func jsonErrorOffset(data []byte) int64 {
	var value any
	err := json.Unmarshal(data, &value)
	if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
		return max(0, syntax.Offset-1)
	}
	return int64(len(data))
}

// body adapts one of the rules' body parsers to a decode function.
func body[T any](parse func(data []byte, loc ...string) (T, []rules.Violation)) func(apix.Input) (T, *apix.Error) {
	return func(in apix.Input) (T, *apix.Error) {
		value, violations := parse(in.Body)
		if len(violations) > 0 || len(bytes.TrimSpace(in.Body)) == 0 {
			var zero T
			return zero, invalidBody(in.Body, violations)
		}
		return value, nil
	}
}

func pathValue(name string) func(apix.Input) (string, *apix.Error) {
	return func(in apix.Input) (string, *apix.Error) { return in.Path(name), nil }
}

func noInput(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

// json200 is the encoder of a plain 200 response.
func json200[T any](body T) apix.Output { return apix.Output{Body: body} }

type createRequest struct {
	draft rules.Draft
	// key is the client's Idempotency-Key, trimmed; empty means every create inserts.
	key string
}

const headerIdempotencyKey = "Idempotency-Key"

func decodeCreate(in apix.Input) (createRequest, *apix.Error) {
	key := in.Header(headerIdempotencyKey)
	if len([]rune(key)) > 256 {
		return createRequest{}, apix.Invalid(apix.Issue{Type: rules.TypeTooLong, Loc: []any{"header", headerIdempotencyKey}})
	}
	draft, refused := body(rules.ParseCreate)(in)
	return createRequest{draft: draft, key: strings.TrimSpace(key)}, refused
}

func decodeCreateBatch(in apix.Input) ([]rules.Draft, *apix.Error) {
	drafts, refused := body(rules.ParseCreateBatch)(in)
	if refused == nil && len(drafts) > rules.MaxCreateBatch {
		return nil, apix.Invalid(apix.Issue{Type: rules.TypeTooMany, Loc: []any{"body"}})
	}
	return drafts, refused
}

type listRequest struct {
	limit, offset          int
	completed              *bool
	conversationID         *string
	start, end             *time.Time
	dueStart, dueEnd       *time.Time
	userAgent, ifNoneMatch string
}

func decodeList(in apix.Input) (listRequest, *apix.Error) {
	q := query{in: in}
	req := listRequest{
		limit: q.integer("limit", 50, 1, 500), offset: q.integer("offset", 0, 0, maxOffset),
		completed: q.flag("completed"), conversationID: q.text("conversation_id"),
		start: q.instant("start_date"), end: q.instant("end_date"),
		dueStart: q.instant("due_start_date"), dueEnd: q.instant("due_end_date"),
		userAgent: in.Header("User-Agent"), ifNoneMatch: in.Header("If-None-Match"),
	}
	return req, q.refusal()
}

// maxOffset is the largest offset this unit parses; the contract has no upper bound.
const maxOffset = 1<<31 - 1

type searchRequest struct {
	query string
	limit int
}

func decodeSearch(in apix.Input) (searchRequest, *apix.Error) {
	q := query{in: in}
	text, present := q.last("query")
	switch {
	case !present:
		q.fail("query", rules.TypeMissing, nil)
	case text == "":
		q.fail("query", rules.TypeTooShort, text)
	}
	req := searchRequest{query: text, limit: q.integer("limit", 10, 1, 50)}
	return req, q.refusal()
}

func decodeIDs(in apix.Input) (*bool, *apix.Error) {
	q := query{in: in}
	return q.flag("completed"), q.refusal()
}

type updateRequest struct {
	id     string
	change rules.Change
}

func decodeUpdate(in apix.Input) (updateRequest, *apix.Error) {
	change, refused := body(rules.ParseUpdate)(in)
	return updateRequest{id: in.Path("action_item_id"), change: change}, refused
}

type toggleRequest struct {
	id        string
	completed bool
}

func decodeToggle(in apix.Input) (toggleRequest, *apix.Error) {
	q := query{in: in}
	completed := q.flag("completed")
	if _, present := q.last("completed"); !present {
		q.fail("completed", rules.TypeMissing, nil)
	}
	if refused := q.refusal(); refused != nil {
		return toggleRequest{}, refused
	}
	return toggleRequest{id: in.Path("action_item_id"), completed: *completed}, nil
}

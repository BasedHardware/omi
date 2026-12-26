package actionitems

import (
	"bytes"
	"encoding/json"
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
	var metadata map[string]any
	msg := "Input should be a valid datetime or date"
	switch kind {
	case rules.TypeMissing:
		msg = "Field required"
	case rules.TypeTooShort:
		metadata = map[string]any{"min_length": 1}
		msg = "String should have at least 1 character"
	}
	q.issues = append(q.issues, apix.Issue{Type: kind, Loc: []any{"query", name}, Input: input, Msg: msg, Context: metadata})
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
	n, issues := apix.QueryInt(q.in, name)
	switch {
	case issues != nil:
		q.issues = append(q.issues, issues...)
	case n < minValue:
		q.issues = append(q.issues, apix.Issue{Type: rules.TypeMin, Loc: []any{"query", name}, Input: raw, Msg: "Input should be greater than or equal to " + strconv.Itoa(minValue), Context: map[string]any{"ge": minValue}})
	case n > maxValue:
		q.issues = append(q.issues, apix.Issue{Type: rules.TypeMax, Loc: []any{"query", name}, Input: raw, Msg: "Input should be less than or equal to " + strconv.Itoa(maxValue), Context: map[string]any{"le": maxValue}})
	}
	return n
}

// flag reads an optional boolean in the spellings the Python contract accepts.
func (q *query) flag(name string) *bool {
	if len(q.in.Query(name)) == 0 {
		return nil
	}
	value, issues := apix.QueryBool(q.in, name)
	if issues != nil {
		q.issues = append(q.issues, issues...)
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
	if epoch, err := strconv.ParseInt(raw, 10, 64); err == nil {
		if epoch < -20000000000 || epoch > 20000000000 {
			return new(time.UnixMilli(epoch).UTC())
		}
		return new(time.Unix(epoch, 0).UTC())
	}
	t, ok := rules.ParseInstant(raw)
	if !ok {
		reason := "invalid character in year"
		if len(raw) < 10 {
			reason = "input is too short"
		} else if _, err := strconv.Atoi(raw[:4]); err == nil {
			reason = "unexpected extra characters at the end of the input"
		}
		q.issues = append(q.issues, apix.Issue{Type: rules.TypeDatetime, Loc: []any{"query", name}, Input: raw,
			Msg: "Input should be a valid datetime or date, " + reason, Context: map[string]any{"error": reason}})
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
// "missing". For one that is not JSON the offset is the shell's to compute; until it does,
// this passes zero (docs/ports/integration/answers/folders-apix-and-registration.md).
func invalidBody(data []byte, violations []rules.Violation) *apix.Error {
	if len(bytes.TrimSpace(data)) == 0 || bytes.Equal(bytes.TrimSpace(data), []byte("null")) {
		return apix.Invalid(apix.Issue{Type: rules.TypeMissing, Loc: []any{"body"}, Msg: "Field required"})
	}
	var body any
	if err := json.Unmarshal(data, &body); err != nil {
		return apix.BadJSON(0)
	}
	issues := make([]apix.Issue, 0, len(violations))
	for _, v := range violations {
		if v.Type == rules.TypeJSONInvalid {
			return apix.BadJSON(0)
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
		issues = append(issues, bodyIssue(body, loc, v))
	}
	return apix.Invalid(issues...)
}

func offendingValue(body any, loc []any, kind string) any {
	input := body
	for _, part := range loc[1:] {
		switch value := input.(type) {
		case map[string]any:
			if key, ok := part.(string); ok && kind != rules.TypeMissing {
				input = value[key]
			}
		case []any:
			if i, ok := part.(int); ok && i >= 0 && i < len(value) {
				input = value[i]
			}
		}
	}
	return input
}

func bodyIssue(body any, loc []any, v rules.Violation) apix.Issue {
	issue := apix.Issue{Type: v.Type, Loc: loc, Input: offendingValue(body, loc, v.Type)}
	switch v.Type {
	case rules.TypeObject:
		issue.Msg = "Input should be a valid dictionary or object to extract fields from"
	case rules.TypeMissing:
		issue.Msg = "Field required"
	case rules.TypeString:
		issue.Msg = "Input should be a valid string"
	case rules.TypeList:
		issue.Msg = "Input should be a valid list"
	case rules.TypeTooLong:
		if issue.Loc[len(issue.Loc)-1] == "description" {
			issue.Msg = "String should have at most 4096 characters"
			issue.Context = map[string]any{"max_length": 4096}
		}
	case rules.TypeTooFew:
		issue.Msg = "List should have at least 1 item after validation, not 0"
		issue.Context = map[string]any{"field_type": "List", "min_length": 1, "actual_length": 0}
	case rules.TypeTooShort:
		issue.Msg = "String should have at least 1 character"
		issue.Context = map[string]any{"min_length": 1}
	case rules.TypeValue:
		if fields, ok := body.(map[string]any); ok && len(v.Loc) == 0 {
			if val, present := fields["description"]; present && val == nil {
				issue.Msg = "Value error, description cannot be null"
				issue.Context = map[string]any{"error": map[string]any{}}
			}
		}
	}
	return issue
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
		return createRequest{}, apix.Invalid(apix.Issue{Type: rules.TypeTooLong, Loc: []any{"header", headerIdempotencyKey}, Msg: "String should have at most 256 characters", Input: key, Context: map[string]any{"max_length": 256}})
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
const maxOffset = int(^uint(0) >> 1)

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

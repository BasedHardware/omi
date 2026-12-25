package searchtools

import (
	"encoding/json"
	"errors"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func invalid(where, key string) *apix.Error {
	return apix.Invalid(apix.Issue{Loc: []any{where, key}, Type: "value_error", Msg: "Invalid value"})
}

func decode(in apix.Input, v any, required ...string) *apix.Error {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(in.Body, &fields); err != nil {
		if syn, ok := errors.AsType[*json.SyntaxError](err); ok {
			return apix.BadJSON(syn.Offset - 1)
		}
		return invalid("body", "")
	}
	if fields == nil {
		return invalid("body", "")
	}
	for _, k := range required {
		if fields[k] == nil {
			return apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", k}, Msg: "Field required"})
		}
		if string(fields[k]) == "null" {
			return invalid("body", k)
		}
	}
	if _, search := v.(*Search); search {
		for _, key := range []string{"limit", "include_transcript", "view"} {
			if string(fields[key]) == "null" {
				return invalid("body", key)
			}
		}
	}
	if err := json.Unmarshal(in.Body, v); err != nil {
		if field, ok := errors.AsType[*json.UnmarshalTypeError](err); ok {
			return invalid("body", field.Field)
		}
		return invalid("body", "")
	}
	return nil
}

type query struct {
	in  apix.Input
	err *apix.Error
}

func (q *query) str(key, def string) string {
	if v := q.in.Query(key); len(v) > 0 {
		return v[len(v)-1]
	}
	return def
}

func (q *query) number(key string, def int) int {
	if len(q.in.Query(key)) == 0 {
		return def
	}
	v, issues := apix.QueryInt(q.in, key)
	if issues != nil {
		q.err = apix.Invalid(issues...)
	}
	return v
}

func (q *query) flag(key string) *bool {
	if len(q.in.Query(key)) == 0 {
		return nil
	}
	v, issues := apix.QueryBool(q.in, key)
	if issues != nil {
		q.err = apix.Invalid(issues...)
	}
	return &v
}

// Filters holds validated list arguments.
type Filters struct {
	Limit                            int
	Offset                           int
	Start, End                       string
	IncludeTranscript                bool
	View                             string
	AsOf                             *time.Time
	Completed                        *bool
	ConversationID, DueStart, DueEnd string
}

func view(v string) bool { return v == "useful_now" || v == "history" || v == "all" }

func listFilters(in apix.Input, name string) (Filters, *apix.Error) {
	q := query{in: in}
	def, upper := 50, 5000
	if name == "get_conversations" {
		def = 20
	}
	if name == "get_action_items" {
		upper = 500
	}
	f := Filters{Limit: q.number("limit", def), Offset: q.number("offset", 0), Start: q.str("start_date", ""), End: q.str("end_date", "")}
	switch name {
	case "get_action_items":
		f.Completed = q.flag("completed")
		f.ConversationID = q.str("conversation_id", "")
		f.DueStart = q.str("due_start_date", "")
		f.DueEnd = q.str("due_end_date", "")
	case "get_conversations":
		b := q.flag("include_transcript")
		f.IncludeTranscript = b == nil || *b
	case "get_memories":
		f.View = q.str("view", "useful_now")
		if !view(f.View) {
			return f, invalid("query", "view")
		}
		if len(in.Query("as_of")) > 0 {
			at, err := time.Parse(time.RFC3339Nano, q.str("as_of", ""))
			if err != nil {
				return f, invalid("query", "as_of")
			}
			f.AsOf = &at
		}
	}
	if q.err != nil {
		return f, q.err
	}
	if f.Limit < 1 || f.Limit > upper {
		return f, invalid("query", "limit")
	}
	if f.Offset < 0 {
		return f, invalid("query", "offset")
	}
	return f, nil
}

// Search carries semantic and optional literal transcript criteria.
type Search struct {
	Query             string     `json:"query"`
	Limit             int        `json:"limit"`
	Start             string     `json:"start_date"`
	End               string     `json:"end_date"`
	IncludeTranscript bool       `json:"include_transcript"`
	Transcript        *string    `json:"transcript_query"`
	Cursor            string     `json:"transcript_cursor"`
	View              string     `json:"view"`
	AsOf              *time.Time `json:"as_of"`
}

func searchBody(in apix.Input, name string) (Search, *apix.Error) {
	s := Search{Limit: 5, IncludeTranscript: true, View: "useful_now"}
	upper := 20
	if name == "search_conversation_chunks" {
		s.Limit = 20
		upper = 30
	}
	if err := decode(in, &s, "query"); err != nil {
		return s, err
	}
	if s.Limit < 1 || s.Limit > upper {
		return s, invalid("body", "limit")
	}
	if name == "search_memories" && !view(s.View) {
		return s, invalid("body", "view")
	}
	if name == "search_conversations" {
		if s.Transcript != nil && (*s.Transcript == "" || utf8.RuneCountInString(*s.Transcript) > 200) {
			return s, invalid("body", "transcript_query")
		}
		if utf8.RuneCountInString(s.Cursor) > 4096 {
			return s, invalid("body", "transcript_cursor")
		}
	}
	return s, nil
}

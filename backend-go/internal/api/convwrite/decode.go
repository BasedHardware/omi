package convwrite

import (
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type fields struct {
	data   map[string]any
	issues []apix.Issue
}

func (f *fields) issue(name, kind string, v any) {
	loc := []any{"body"}
	if name != "" {
		loc = append(loc, name)
	}
	f.issues = append(f.issues, apix.Issue{Loc: loc, Type: kind, Input: v, Msg: "Invalid field"})
}

func (f *fields) required(k string) (any, bool) {
	v, ok := f.data[k]
	if !ok {
		f.issue(k, "missing", nil)
	}
	return v, ok
}

func (f *fields) str(k string, minLen, maxLen int) string {
	v, exists := f.required(k)
	if !exists {
		return ""
	}
	s, ok := v.(string)
	switch {
	case !ok:
		f.issue(k, "string_type", v)
	case utf8.RuneCountInString(s) < minLen:
		f.issue(k, "string_too_short", v)
	case maxLen > 0 && utf8.RuneCountInString(s) > maxLen:
		f.issue(k, "string_too_long", v)
	}
	return s
}

func (f *fields) list(k string) []any {
	v, exists := f.required(k)
	a, ok := v.([]any)
	if exists && !ok {
		f.issue(k, "list_type", v)
	}
	return a
}

func (f *fields) strings(k string, minLen, maxLen int) []string {
	a := f.list(k)
	var out []string
	if a != nil && len(a) < minLen {
		f.issue(k, "too_short", a)
	}
	if maxLen > 0 && len(a) > maxLen {
		f.issue(k, "too_long", a)
	}
	for i, v := range a {
		s, ok := v.(string)
		if !ok {
			f.issues = append(f.issues, apix.Issue{Loc: []any{"body", k, i}, Type: "string_type", Input: v})
		}
		out = append(out, s)
	}
	return out
}

func scalar(v any) apix.Input {
	return apix.Input{Query: func(string) []string { return []string{fmt.Sprint(v)} }}
}

func (f *fields) boolean(k string) bool {
	v, exists := f.required(k)
	b, issues := apix.QueryBool(scalar(v), k)
	if exists && len(issues) > 0 {
		f.issue(k, "bool_parsing", v)
	}
	return b
}

func (f *fields) parallel(r *Request, k string) {
	for i, v := range f.list(k) {
		n, issues := apix.QueryInt(scalar(v), k)
		if len(issues) > 0 {
			f.issues = append(f.issues, apix.Issue{Loc: []any{"body", k, i}, Type: "int_parsing", Input: v})
		}
		r.Indices = append(r.Indices, n)
	}
	for i, v := range f.list("values") {
		b, issues := apix.QueryBool(scalar(v), "values")
		if len(issues) > 0 {
			f.issues = append(f.issues, apix.Issue{Loc: []any{"body", "values", i}, Type: "bool_parsing", Input: v})
		}
		r.Values = append(r.Values, b)
	}
	if len(f.issues) == 0 && len(r.Indices) != len(r.Values) {
		f.issue("", "value_error", f.data)
	}
}

func (f *fields) body(r *Request) {
	switch r.Action {
	case "summary":
		r.Text = f.str("content", 1, 10000)
		if f.data["app_id"] != nil {
			s := f.str("app_id", 0, 0)
			r.AppID = &s
		}
	case "text":
		r.SegmentID = f.str("segment_id", 1, 0)
		r.Text = f.str("text", 1, 10000)
	case "link":
		r.Value = f.str("event_id", 0, 0)
	case "events":
		f.parallel(r, "events_idx")
	case "tasks":
		f.parallel(r, "items_idx")
	case "rename":
		r.Old = f.str("old_description", 0, 0)
		r.Text = f.str("description", 0, 0)
	case "remove":
		r.Text = f.str("description", 0, 0)
		r.Flag = f.boolean("completed")
	case "merge":
		r.IDs = f.strings("conversation_ids", 2, 0)
		_, present := f.data["reprocess"]
		r.Flag = !present || f.boolean("reprocess")
	case "email":
		r.IDs = f.strings("recipient_emails", 1, 5)
	case "speaker", "bulk":
		r.IDs = f.strings("segment_ids", 0, 0)
		r.Kind = f.str("assign_type", 0, 0)
		if f.data["value"] != nil {
			r.Value = f.str("value", 0, 0)
		}
	}
}

func decode(action string, body bool, in apix.Input) (Request, *apix.Error) {
	r := Request{Action: action, ID: in.Path("conversation_id"), Train: true}
	if body && (action != "speaker" || len(in.Body) != 0 && string(in.Body) != "null") {
		var f fields
		if len(in.Body) == 0 {
			return r, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "missing", Msg: "Field required"})
		}
		var v any
		if err := json.Unmarshal(in.Body, &v); err != nil {
			return r, badBody(err)
		}
		var ok bool
		if f.data, ok = v.(map[string]any); !ok {
			return r, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "model_attributes_type", Input: v})
		}
		f.body(&r)
		if len(f.issues) > 0 {
			return r, apix.Invalid(f.issues...)
		}
	}
	if err := query(&r, in); err != nil {
		return r, err
	}
	if action == "segment" || action == "speaker" || action == "bulk" {
		switch r.Kind {
		case "is_user", "person_id", "not_a_person":
		default:
			return r, Refuse(400, "Invalid assign type")
		}
		if r.Value == "null" {
			r.Value = ""
		}
	}
	return r, nil
}

func query(r *Request, in apix.Input) *apix.Error {
	var issues []apix.Issue
	switch r.Action {
	case "title":
		r.Text, issues = apix.QueryString(in, "title")
	case "starred":
		r.Flag, issues = apix.QueryBool(in, "starred")
	case "visibility":
		r.Value, issues = apix.QueryString(in, "value")
		if issues == nil && r.Value != "private" && r.Value != "public" && r.Value != "shared" {
			issues = []apix.Issue{{Type: "enum", Loc: []any{"query", "value"}, Input: r.Value}}
		}
	case "delete":
		if len(in.Query("cascade")) > 0 {
			r.Flag, issues = apix.QueryBool(in, "cascade")
		}
	case "segment", "speaker":
		return assignment(r, in)
	case "reprocess":
		r.Language, _ = apix.QueryString(in, "language_code")
		if app, e := apix.QueryString(in, "app_id"); e == nil {
			r.AppID = &app
		}
		if source, e := apix.QueryString(in, "source"); e == nil {
			if source != "omi" {
				return apix.Invalid(apix.Issue{Loc: []any{"query", "source"}, Type: "literal_error", Input: source})
			}
			if r.AppID != nil && *r.AppID != "" {
				return Refuse(400, "app_id and source=omi are mutually exclusive")
			}
			r.Source = source
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	return nil
}

func assignment(r *Request, in apix.Input) *apix.Error {
	key := "segment_idx"
	if r.Action == "speaker" {
		key = "speaker_id"
	}
	n, issues := apix.QueryInt(scalar(in.Path(key)), key)
	if len(issues) > 0 {
		issues[0].Loc[0] = "path"
		return apix.Invalid(issues...)
	}
	r.Kind, issues = apix.QueryString(in, "assign_type")
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	r.Value, _ = apix.QueryString(in, "value")
	if len(in.Query("use_for_speech_training")) > 0 {
		r.Train, issues = apix.QueryBool(in, "use_for_speech_training")
		if len(issues) > 0 {
			return apix.Invalid(issues...)
		}
	}
	if r.Action == "segment" {
		r.Index = &n
		return nil
	}
	r.Speaker = &n
	if (len(in.Query("start")) == 0) != (len(in.Query("end")) == 0) {
		return Refuse(422, "Supply both start and end for a speaker assignment range")
	}
	if len(in.Query("start")) > 0 {
		r.Range = new([2]float64)
		for i, k := range []string{"start", "end"} {
			s, _ := apix.QueryString(in, k)
			v, err := strconv.ParseFloat(s, 64)
			if err != nil {
				return apix.Invalid(apix.Issue{Type: "float_parsing", Loc: []any{"query", k}, Input: s})
			}
			r.Range[i] = v
		}
	}
	return nil
}

func badBody(err error) *apix.Error {
	if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
		return apix.BadJSON(max(0, syntax.Offset-1))
	}
	return apix.BadJSON(0)
}

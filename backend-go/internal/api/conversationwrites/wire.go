package conversationwrites

import (
	"encoding/json"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decode(in apix.Input, kind Kind) (Edit, *apix.Error) {
	edit := Edit{ID: in.Path("conversation_id"), Kind: kind}
	switch kind {
	case Title:
		edit.Text = queryLast(in, "title")
		if len(in.Query("title")) == 0 {
			return edit, invalid("query", "title", "missing")
		}
	case Starred:
		if len(in.Query("starred")) == 0 {
			return edit, invalid("query", "starred", "missing")
		}
		switch strings.ToLower(queryLast(in, "starred")) {
		case "1", "true", "t", "yes", "y", "on":
			edit.Starred = true
		case "0", "false", "f", "no", "n", "off":
		default:
			return edit, invalid("query", "starred", "bool_parsing")
		}
	case Visibility:
		edit.Text = queryLast(in, "value")
		if len(in.Query("value")) == 0 {
			return edit, invalid("query", "value", "missing")
		}
		if !rules.Visibility(edit.Text) {
			return edit, invalid("query", "value", "enum")
		}
	case Summary:
		var body struct {
			AppID   *string `json:"app_id"`
			Content *string `json:"content"`
		}
		if err := parseBody(in.Body, &body); err != nil {
			return edit, err
		}
		if body.Content == nil {
			return edit, invalid("body", "content", "missing")
		}
		edit.AppID, edit.Text = body.AppID, *body.Content
	case Events:
		return decodeEvents(in.Body, edit)
	}
	return edit, nil
}

func decodeEvents(raw []byte, edit Edit) (Edit, *apix.Error) {
	var body struct {
		Indices []*int  `json:"events_idx"`
		Values  []*bool `json:"values"`
	}
	if err := parseBody(raw, &body); err != nil {
		return edit, err
	}
	if body.Indices == nil {
		return edit, invalid("body", "events_idx", "missing")
	}
	if body.Values == nil {
		return edit, invalid("body", "values", "missing")
	}
	if len(body.Indices) != len(body.Values) {
		return edit, apix.Invalid(apix.Issue{
			Type: "value_error", Loc: []any{"body"}, Msg: "Value error, events_idx and values must have the same length",
			Input: json.RawMessage(raw),
		})
	}
	for i, index := range body.Indices {
		if index == nil || body.Values[i] == nil {
			return edit, invalid("body", "events_idx", "int_type")
		}
		edit.Indices = append(edit.Indices, *index)
		edit.Values = append(edit.Values, *body.Values[i])
	}
	return edit, nil
}

func parseBody(raw []byte, dst any) *apix.Error {
	if err := json.Unmarshal(raw, dst); err != nil {
		if !json.Valid(raw) {
			return apix.BadJSON(0)
		}
		return apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}})
	}
	return nil
}

func invalid(source, field, kind string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: kind, Loc: []any{source, field}})
}

func queryLast(in apix.Input, key string) string {
	values := in.Query(key)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

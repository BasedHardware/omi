package pilot

import "encoding/json"

// DecodeCreate validates a POST /v3/memories body. The fixture reproduces the validation
// refusals only, so it always returns a reply: 422 for a body Python rejects, and the
// outside-fixture reply for one Python would persist.
func DecodeCreate(body []byte) *Reply {
	var fields map[string]any
	if err := json.Unmarshal(body, &fields); err != nil {
		return outsideFixture("a create body that is not a JSON object")
	}
	content, has := fields["content"]
	if !has {
		return refuse(422, []validationWire{{Type: "missing", Loc: []any{"body", "content"}, Msg: "Field required", Input: fields}})
	}
	if _, ok := content.(string); !ok {
		return refuse(422, []validationWire{{Type: "string_type", Loc: []any{"body", "content"}, Msg: "Input should be a valid string", Input: content}})
	}
	return outsideFixture("a create that persists")
}

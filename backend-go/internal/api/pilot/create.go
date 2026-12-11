package pilot

import "encoding/json"

// DecodeCreate validates a POST /v3/memories body. The fixture reproduces the validation
// refusals only, so it always returns a reply: 422 for a body Python rejects, and the
// outside-fixture reply for one Python would persist.
func DecodeCreate(body []byte) *Reply {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(body, &fields); err != nil {
		return outsideFixture("a create body that is not a JSON object")
	}
	if _, has := fields["content"]; !has {
		var input any
		if err := json.Unmarshal(body, &input); err != nil {
			return outsideFixture("a create body that is not a JSON object")
		}
		return refuse(422, []validationWire{{Type: "missing", Loc: []any{"body", "content"}, Msg: "Field required", Input: input}})
	}
	return outsideFixture("a create that persists")
}

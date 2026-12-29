package chatsessions

import (
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Link is the bearer URL and the token used by the public chat viewer.
type Link struct {
	URL   string `json:"url"`
	Token string `json:"token"`
}

// SharedChat contains only the display name and the requested message excerpts.
type SharedChat struct {
	Sender   string    `json:"sender_name"`
	Messages []Excerpt `json:"messages"`
	Count    int       `json:"count"`
}

// Excerpt is the complete public projection of a shared message.
type Excerpt struct {
	ID      string `json:"id"`
	Text    string `json:"text"`
	Sender  string `json:"sender"`
	Created string `json:"created_at"`
}

func sharedRoute(store ShareStore) apix.Route {
	r := route(apix.EffectPureRead, "GET", "/v2/messages/shared/{token}", false, func(in apix.Input) (string, *apix.Error) { return in.Path("token"), nil }, store.Shared)
	r.Policy.Auth = []apix.AuthClass{apix.AuthNone}
	r.Policy.Deletion = apix.GateNone
	r.Policy.Surface = apix.SurfaceSharedPublic
	return r
}

func decodeShare(in apix.Input) ([]string, *apix.Error) {
	f, err := bodyObject(in)
	if err != nil {
		return nil, err
	}
	var raw []json.RawMessage
	if data := f["message_ids"]; data != nil && (json.Unmarshal(data, &raw) != nil || raw == nil) {
		return nil, apix.Invalid(apix.Issue{Type: "list_type", Loc: []any{"body", "message_ids"}, Msg: "Input should be a valid list", Input: data})
	}
	if len(raw) == 0 {
		return nil, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "No message IDs provided"}
	}
	var v validation
	ids := make([]string, len(raw))
	for i, b := range raw {
		if string(b) == "null" || json.Unmarshal(b, &ids[i]) != nil {
			v.issues = append(v.issues, apix.Issue{Type: "string_type", Loc: []any{"body", "message_ids", i}, Msg: "Input should be a valid string", Input: b})
		}
	}
	return ids, v.err()
}

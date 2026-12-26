package chatsessions

import (
	"bytes"
	"encoding/json"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// DeviceResult retains object order for the Python JSON byte limit.
type DeviceResult struct {
	ID      string
	Payload string
}

func deviceRoute(store MobileStore) apix.Route {
	r := route(apix.EffectMutation, "POST", "/v2/messages/device-tool/{call_id}/result", true, decodeDevice, store.Deliver)
	r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	r.Policy.MaxBodyBytes = 1 << 20
	r.Policy.RateLimit = apix.RateLimit{Name: "chat:device_tool_result", Subject: apix.SubjectUID, Max: 600, Window: time.Hour, Outage: apix.OutageRefuse}
	return r
}

func decodeDevice(in apix.Input) (DeviceResult, *apix.Error) {
	fields, err := bodyObject(in)
	if err != nil {
		return DeviceResult{}, err
	}
	raw, ok := fields["result"]
	if !ok {
		return DeviceResult{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", "result"}, Msg: "Field required", Input: fields})
	}
	if !bytes.HasPrefix(bytes.TrimSpace(raw), []byte("{")) {
		return DeviceResult{}, apix.Invalid(apix.Issue{Type: "dict_type", Loc: []any{"body", "result"}, Msg: "Input should be a valid dictionary", Input: json.RawMessage(raw)})
	}
	id := in.Path("call_id")
	if id == "" || utf8.RuneCountInString(id) > 100 {
		return DeviceResult{}, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Invalid call_id"}
	}
	return DeviceResult{ID: id, Payload: string(raw)}, nil
}

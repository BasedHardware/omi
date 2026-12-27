package chatsessions

import (
	"bytes"
	"encoding/json"
	"errors"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// SaveRequest preserves omitted session IDs for the retry fingerprint.
type SaveRequest struct {
	Platform, Agent, Build, Version  string
	Text, Sender, Source             string
	App, Session, Metadata, ClientID *string
	Blocks                           []map[string]any
	Revision                         *int64
}

// Saved returns Python's isoformat string, including the UTC offset.
type Saved struct {
	ID        string  `json:"id"`
	CreatedAt string  `json:"created_at"`
	Session   *string `json:"session_id"`
	Created   bool    `json:"created"`
	Updated   bool    `json:"updated"`
	Revision  *int64  `json:"journal_revision"`
}

func saveRoute(store MobileStore) apix.Route {
	r := route(apix.EffectMutation, "POST", "/v2/desktop/messages", true, decodeSave, store.Save)
	r.Policy.Headers = []string{"X-App-Platform", "User-Agent", "X-App-Build", "X-App-Version"}
	r.Policy.AuthActivity = apix.AuthWithActivityHooks
	r.Policy.MaxBodyBytes = unboundedBodyBytes
	return r
}

func decodeSave(in apix.Input) (SaveRequest, *apix.Error) {
	f, err := bodyObject(in)
	if err != nil {
		return SaveRequest{}, err
	}
	var v validation
	req := SaveRequest{Platform: in.Header("X-App-Platform"), Agent: in.Header("User-Agent"), Build: in.Header("X-App-Build"), Version: in.Header("X-App-Version")}
	if text := v.required(f, "text", 100000); text != nil {
		req.Text = *text
		if req.Text == "" {
			v.issue("string_too_short", "body", "text", "String should have at least 1 character", "")
			v.issues[len(v.issues)-1].Context = map[string]any{"min_length": 1}
		}
	}
	if sender := v.required(f, "sender", len(in.Body)); sender != nil {
		req.Sender = *sender
		v.pattern("sender", req.Sender, "^(human|ai)$")
	}
	req.App = v.optionalString(f, "app_id", 200)
	req.Session = v.optionalString(f, "session_id", 200)
	req.Metadata = v.optionalString(f, "metadata", len(in.Body))
	req.Blocks = v.blocks(f["content_blocks"])
	req.ClientID = v.optionalString(f, "client_message_id", len(in.Body))
	if req.ClientID != nil {
		v.pattern("client_message_id", *req.ClientID, "^[A-Za-z0-9_-]{1,128}$")
	}
	req.Source = "desktop_chat"
	if f["message_source"] != nil {
		if source := v.required(f, "message_source", len(in.Body)); source != nil {
			req.Source = *source
			v.pattern("message_source", req.Source, "^(desktop_chat|realtime_voice)$")
		}
	}
	revision := f["journal_revision"]
	var digits string
	if json.Unmarshal(revision, &digits) == nil && groupedDigits.MatchString(digits) {
		revision = json.RawMessage(strings.ReplaceAll(string(revision), "_", ""))
	}
	const upper = 9007199254740991
	original := f["journal_revision"]
	integer := strings.TrimSpace(scalar(revision))
	if _, parseErr := strconv.ParseInt(integer, 10, 64); errors.Is(parseErr, strconv.ErrRange) && decimalDigits.MatchString(integer) {
		revision = json.RawMessage("9007199254740992")
		if strings.HasPrefix(integer, "-") {
			revision = json.RawMessage("-1")
		}
	}
	n := len(v.issues)
	req.Revision = v.bodyInt(revision, "journal_revision", 1, upper)
	if len(v.issues) > n {
		v.issues[n].Input = original
	}
	return req, v.err()
}

func (v *validation) blocks(raw json.RawMessage) []map[string]any {
	if raw == nil || string(raw) == "null" {
		return nil
	}
	var items []json.RawMessage
	if err := json.Unmarshal(raw, &items); err != nil {
		v.issue("list_type", "body", "content_blocks", "Input should be a valid list", raw)
		return nil
	}
	out := make([]map[string]any, len(items))
	for i, item := range items {
		d := json.NewDecoder(bytes.NewReader(item))
		d.UseNumber()
		if err := d.Decode(&out[i]); err != nil || out[i] == nil {
			v.issues = append(v.issues, apix.Issue{Type: "dict_type", Loc: []any{"body", "content_blocks", i}, Msg: "Input should be a valid dictionary", Input: item})
		}
	}
	return out
}

var decimalDigits = regexp.MustCompile(`^[+-]?[0-9]+$`)
var groupedDigits = regexp.MustCompile(`^\s*[-+]?[0-9]+(_[0-9]+)+(\.0+)?\s*$`)

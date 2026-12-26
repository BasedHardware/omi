package chatsessions

import (
	"bytes"
	"encoding/json"
	"math"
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
	ID        string `json:"id"`
	CreatedAt string `json:"created_at"`
	Session   any    `json:"session_id"`
	Created   bool   `json:"created"`
	Updated   bool   `json:"updated"`
	Revision  any    `json:"journal_revision"`
}

func saveRoute(store MobileStore) apix.Route {
	r := route(apix.EffectMutation, "POST", "/v2/desktop/messages", true, decodeSave, store.Save)
	r.Policy.Headers = []string{"X-App-Platform", "User-Agent", "X-App-Build", "X-App-Version"}
	r.Policy.MaxBodyBytes = 1 << 20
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
	req.Revision = v.bodyInt(f["journal_revision"], "journal_revision", 1, 9007199254740991)
	return req, v.err()
}

func (v *validation) required(fields map[string]json.RawMessage, key string, maxLen int) *string {
	if fields[key] == nil {
		v.issue("missing", "body", key, "Field required", fields)
		return nil
	}
	if string(fields[key]) == "null" {
		v.issue("string_type", "body", key, "Input should be a valid string", nil)
		return nil
	}
	return v.optionalString(fields, key, maxLen)
}

func (v *validation) pattern(name, value, pattern string) {
	if ok, err := regexp.MatchString(pattern, value); err != nil || !ok {
		v.issue("string_pattern_mismatch", "body", name, "String should match pattern '"+pattern+"'", value)
		v.issues[len(v.issues)-1].Context = map[string]any{"pattern": pattern}
	}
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

func (v *validation) bodyInt(raw json.RawMessage, key string, minimum, maximum int64) *int64 {
	if raw == nil || string(raw) == "null" {
		return nil
	}

	value := string(raw)
	switch raw[0] {
	case '"':
		if err := json.Unmarshal(raw, &value); err != nil {
			return nil
		}
	case 't':
		value = "1"
	case 'f':
		value = "0"
	case '{', '[':
		v.issue("int_type", "body", key, "Input should be a valid integer", raw)
		return nil
	default:
		if strings.ContainsAny(value, ".eE") {
			f, err := strconv.ParseFloat(value, 64)
			if err != nil || math.Trunc(f) != f {
				v.issue("int_from_float", "body", key, "Input should be a valid integer, got a number with a fractional part", raw)
				return nil
			}
			value = strconv.FormatFloat(f, 'f', 0, 64)
		}
	}
	value = strings.TrimSpace(value)
	if whole, part, ok := strings.Cut(value, "."); ok && part != "" && strings.Trim(part, "0") == "" {
		value = whole
	}
	n, err := strconv.ParseInt(value, 10, 64)
	switch {
	case err != nil:
		v.issue("int_parsing", "body", key, "Input should be a valid integer, unable to parse string as an integer", raw)
	case n < minimum:
		v.issue("greater_than_equal", "body", key, "Input should be greater than or equal to "+strconv.FormatInt(minimum, 10), raw)
		v.issues[len(v.issues)-1].Context = map[string]any{"ge": minimum}
	case n > maximum:
		v.issue("less_than_equal", "body", key, "Input should be less than or equal to "+strconv.FormatInt(maximum, 10), raw)
		v.issues[len(v.issues)-1].Context = map[string]any{"le": maximum}
	}
	return &n
}

package usercontent

import (
	"encoding/hex"
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decodeWebhookType(in apix.Input) (WebhookType, *apix.Error) {
	kind, v := webhookType(in)
	if v != nil {
		return "", apix.Invalid(*v)
	}
	return kind, nil
}
func webhookType(in apix.Input) (WebhookType, *apix.Issue) {
	kind := WebhookType(in.Path("wtype"))
	switch kind {
	case AudioBytes, AudioBytesWebsocket, RealtimeTranscript, MemoryCreated, DaySummary, ButtonEventWebhook:
		return kind, nil
	default:
		const expected = "'audio_bytes', 'audio_bytes_websocket', 'realtime_transcript', 'memory_created', 'day_summary' or 'button_event'"
		return "", &apix.Issue{
			Type: "enum", Loc: []any{"path", "wtype"}, Input: kind,
			Msg: "Input should be " + expected, Context: map[string]any{"expected": expected},
		}
	}
}

type webhookSetting struct {
	kind WebhookType
	url  string
}

func decodeWebhookSetting(in apix.Input) (webhookSetting, *apix.Error) {
	kind, pathIssue := webhookType(in)
	issues := addIssue(nil, pathIssue)
	body, refused := sliceBBody(in)
	if refused != nil {
		if len(issues) == 0 || !json.Valid(in.Body) || string(in.Body) == "null" {
			return webhookSetting{}, refused
		}
		return webhookSetting{}, apix.Invalid(append(issues, apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: json.RawMessage(in.Body)})...)
	}
	url, issue := bodyString(body, "url")
	if issues = addIssue(issues, issue); len(issues) > 0 {
		return webhookSetting{}, apix.Invalid(issues...)
	}
	return webhookSetting{kind: kind, url: url}, nil
}

func sliceBBody(in apix.Input) (map[string]json.RawMessage, *apix.Error) {
	if len(in.Body) == 0 {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	return bodyObject(in)
}

func decodeButtonEvent(in apix.Input) (ButtonEvent, *apix.Error) {
	body, refused := sliceBBody(in)
	if refused != nil {
		return ButtonEvent{}, refused
	}

	var event ButtonEvent
	var issues []apix.Issue
	gesture, issue := bodyGesture(body)
	issues = addIssue(issues, issue)
	device, issue := bodyIdentifier(body, "device_id")
	issues = addIssue(issues, issue)
	eventID, issue := bodyUUID(body)
	issues = addIssue(issues, issue)
	timestamp, issue := bodyTimestamp(body)
	issues = addIssue(issues, issue)
	if raw, exists := body["session_id"]; exists && string(raw) != "null" {
		session, invalidSession := bodyIdentifier(body, "session_id")
		issues = addIssue(issues, invalidSession)
		event.SessionID = &session
	}
	if len(issues) != 0 {
		return ButtonEvent{}, apix.Invalid(issues...)
	}
	event.Gesture, event.DeviceID, event.EventID, event.Timestamp = gesture, device, eventID, timestamp
	return event, nil
}

func addIssue(issues []apix.Issue, issue *apix.Issue) []apix.Issue {
	if issue != nil {
		return append(issues, *issue)
	}
	return issues
}

func bodyString(body map[string]json.RawMessage, field string) (string, *apix.Issue) {
	raw, exists := body[field]
	if !exists {
		return "", bodyIssue(field, "missing", "Field required", nil)
	}
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		return "", bodyIssue(field, "string_type", "Input should be a valid string", nil)
	}
	text, ok := value.(string)
	if !ok {
		return "", bodyIssue(field, "string_type", "Input should be a valid string", value)
	}
	return text, nil
}

func bodyIssue(field, kind, message string, value any) *apix.Issue {
	return &apix.Issue{Type: kind, Loc: []any{"body", field}, Msg: message, Input: value}
}

func bodyGesture(body map[string]json.RawMessage) (string, *apix.Issue) {
	const field = "button_event"
	raw, exists := body[field]
	if !exists {
		return "", bodyIssue(field, "missing", "Field required", nil)
	}
	var input any
	if err := json.Unmarshal(raw, &input); err != nil {
		input = nil
	}
	if gesture, ok := input.(string); ok {
		switch gesture {
		case "single_tap", "double_tap", "long_tap":
			return gesture, nil
		}
	}
	const expected = "'single_tap', 'double_tap' or 'long_tap'"
	v := bodyIssue(field, "literal_error", "Input should be "+expected, input)
	v.Context = map[string]any{"expected": expected}
	return "", v
}

func bodyIdentifier(body map[string]json.RawMessage, field string) (string, *apix.Issue) {
	text, issue := bodyString(body, field)
	switch {
	case issue != nil:
		return "", issue
	case text == "":
		return "", bodyIssue(field, "string_too_short", "String should have at least 1 character", text)
	case utf8.RuneCountInString(text) > 128:
		return "", bodyIssue(field, "string_too_long", "String should have at most 128 characters", text)
	default:
		return text, nil
	}
}

func bodyUUID(body map[string]json.RawMessage) (string, *apix.Issue) {
	const field = "event_id"
	text, issue := bodyString(body, field)
	if issue != nil {
		if issue.Type != "missing" {
			return "", bodyIssue(field, "uuid_type", "UUID input should be a string, bytes or UUID object", issue.Input)
		}
		return "", issue
	}
	if id, valid := canonicalUUID(text); valid {
		return id, nil
	}
	return "", bodyIssue(field, "uuid_parsing", "Input should be a valid UUID", text)
}

func canonicalUUID(text string) (string, bool) {
	switch {
	case strings.HasPrefix(text, "urn:uuid:"):
		text = strings.TrimPrefix(text, "urn:uuid:")
	case len(text) == 38 && strings.HasPrefix(text, "{") && strings.HasSuffix(text, "}"):
		text = text[1 : len(text)-1]
	}
	if len(text) == 36 {
		if text[8] != '-' || text[13] != '-' || text[18] != '-' || text[23] != '-' {
			return "", false
		}
		text = strings.ReplaceAll(text, "-", "")
	}
	if len(text) != 32 {
		return "", false
	}
	if _, err := hex.DecodeString(text); err != nil {
		return "", false
	}
	text = strings.ToLower(text)
	return text[:8] + "-" + text[8:12] + "-" + text[12:16] + "-" + text[16:20] + "-" + text[20:], true
}

func bodyTimestamp(body map[string]json.RawMessage) (string, *apix.Issue) {
	const field = "timestamp"
	raw, exists := body[field]
	if !exists {
		return "", bodyIssue(field, "missing", "Field required", nil)
	}
	var input any
	if err := json.Unmarshal(raw, &input); err != nil {
		return "", bodyIssue(field, "datetime_type", "Input should be a valid datetime", nil)
	}
	switch value := input.(type) {
	case float64:
		if stamp, ok := unixTimestamp(value); ok {
			return stamp, nil
		}
	case string:
		return textTimestamp(value)
	default:
		return "", bodyIssue(field, "datetime_type", "Input should be a valid datetime", input)
	}
	return "", bodyIssue(field, "datetime_parsing", "Input should be a valid datetime", input)
}

func textTimestamp(value string) (string, *apix.Issue) {
	const field = "timestamp"
	if seconds, err := strconv.ParseFloat(value, 64); err == nil {
		if stamp, ok := unixTimestamp(seconds); ok {
			return stamp, nil
		}
	}
	normalized := strings.NewReplacer("t", "T", " ", "T", "_", "T", "z", "Z", "−", "-").Replace(value)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z07:00", "2006-01-02T15:04Z0700"} {
		if stamp, err := time.Parse(layout, normalized); err == nil && stamp.Year() > 0 {
			_, offset := stamp.Zone()
			if offset > -86400 && offset < 86400 {
				return isoTimestamp(stamp), nil
			}
		}
	}
	for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if _, err := time.Parse(layout, normalized); err == nil {
			return "", bodyIssue(field, "timezone_aware", "Input should have timezone info", value)
		}
	}
	return "", bodyIssue(field, "datetime_from_date_parsing", "Input should be a valid datetime or date", value)
}

func unixTimestamp(seconds float64) (string, bool) {
	if math.Abs(seconds) > 20_000_000_000 {
		seconds /= 1000
	}
	if math.IsNaN(seconds) || seconds < -62135596800 || seconds >= 253402300800 {
		return "", false
	}
	whole, fraction := math.Modf(seconds)
	return isoTimestamp(time.Unix(int64(whole), int64(math.Round(fraction*1e6))*1000).UTC()), true
}

func isoTimestamp(timestamp time.Time) string {
	timestamp = timestamp.Truncate(time.Microsecond)
	if timestamp.Nanosecond() != 0 {
		return timestamp.Format("2006-01-02T15:04:05.000000-07:00")
	}
	return timestamp.Format("2006-01-02T15:04:05-07:00")
}

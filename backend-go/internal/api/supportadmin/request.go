package supportadmin

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"io"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func fault(status int, reason apix.Reason, detail any) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

func invalid(detail string) *apix.Error     { return fault(422, apix.ReasonInvalidRequest, detail) }
func missing(detail string) *apix.Error     { return fault(404, reasonNotFound, detail) }
func unavailable(detail string) *apix.Error { return fault(503, reasonUnavailable, detail) }

func validationError(source, field, kind, msg string, input any, bounds map[string]any) *apix.Error {
	detail := map[string]any{"loc": []string{source, field}, "type": kind, "msg": msg, "input": input}
	if bounds != nil {
		detail["ctx"] = bounds
	}
	return fault(422, apix.ReasonInvalidRequest, []map[string]any{detail})
}

func operatorField(raw, name string, limit int, optional bool) (string, *apix.Error) {
	value := strings.TrimSpace(percentDecode(raw))
	if value == "" && !optional {
		return "", invalid(name + " is required")
	}
	if strings.ContainsAny(value, "\r\n") || utf8.RuneCountInString(value) > limit {
		return "", invalid(name + " must be one line of at most " + strconv.Itoa(limit) + " characters")
	}
	return value, nil
}

// Match urllib.parse.unquote, including literal plus signs and malformed escapes.
func percentDecode(raw string) string {
	var decoded strings.Builder
	for i := 0; i < len(raw); i++ {
		if raw[i] == '%' && i+2 < len(raw) {
			if b, err := strconv.ParseUint(raw[i+1:i+3], 16, 8); err == nil && raw[i+1] != '+' {
				decoded.WriteByte(byte(b))
				i += 2
				continue
			}
		}
		decoded.WriteByte(raw[i])
	}
	return strings.ToValidUTF8(decoded.String(), "\uFFFD")
}

func query(in apix.Input, name string) string {
	if values := in.Query(name); len(values) > 0 {
		return values[len(values)-1]
	}
	return ""
}

func emptyRequest(apix.Input) (request, *apix.Error) { return request{}, nil }

func decodeLookup(in apix.Input) (request, *apix.Error) {
	email := strings.ToLower(strings.TrimSpace(query(in, "email")))
	local, domain, ok := strings.Cut(email, "@")
	if !ok || local == "" || len(local) > 64 || len(email) > 254 || !validEmailDomain(domain) ||
		strings.HasPrefix(local, ".") || strings.HasSuffix(local, ".") || strings.Contains(local, "..") ||
		strings.ContainsAny(local, ",*<>\"\\:;[]()") ||
		strings.ContainsFunc(email, func(r rune) bool { return unicode.IsSpace(r) || unicode.IsControl(r) }) {
		return request{}, invalid("A single exact email is required")
	}
	return request{email: email, attributes: Attributes{TargetSource: "email_lookup"}}, nil
}

func validEmailDomain(domain string) bool {
	labels := strings.Split(domain, ".")
	if len(labels) < 2 {
		return false
	}
	for _, label := range labels {
		if label == "" || len(label) > 63 || label[0] == '-' || label[len(label)-1] == '-' ||
			strings.ContainsFunc(label, func(r rune) bool { return !unicode.IsLetter(r) && !unicode.IsDigit(r) && r != '-' }) {
			return false
		}
	}
	return true
}

func decodeTrace(in apix.Input) (request, *apix.Error) {
	req, refusal := decodeLookup(in)
	if refusal != nil {
		return request{}, refusal
	}
	from, refusal := isoTime(query(in, "from"))
	if refusal != nil {
		return request{}, refusal
	}
	to, refusal := isoTime(query(in, "to"))
	if refusal != nil {
		return request{}, refusal
	}
	if span := to.Sub(from); span <= 0 || span > 7*24*time.Hour {
		return request{}, invalid("Window must be greater than zero and at most 7 days")
	}
	req.attributes.WindowFrom, req.attributes.WindowTo = from, to
	return req, nil
}

func isoTime(value string) (time.Time, *apix.Error) {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05-0700"} {
		if stamp, err := time.Parse(layout, strings.Replace(value, " ", "T", 1)); err == nil {
			return stamp.UTC(), nil
		}
	}
	for _, layout := range []string{time.DateOnly, "2006-01-02T15:04", "2006-01-02T15:04:05"} {
		if _, err := time.Parse(layout, strings.Replace(value, " ", "T", 1)); err == nil {
			return time.Time{}, invalid("Timezone-aware timestamps are required")
		}
	}
	return time.Time{}, invalid("ISO-8601 timestamps are required")
}

func decodeTarget(in apix.Input) (request, *apix.Error) {
	uid, ok := ParseTarget(in.Path("uid"))
	if !ok {
		return request{}, invalid("Invalid target uid")
	}
	return request{target: uid}, nil
}

func decodeFlagged(in apix.Input) (request, *apix.Error) {
	limit, refusal := queryLimit(in, 50, 1, 200, true)
	if refusal != nil {
		return request{}, refusal
	}
	stage := query(in, "stage")
	switch stage {
	case "", "none", "warning", "throttle", "restrict":
	default:
		// Unknown stage values have no matching rows and are never copied to audit.
		stage = "unknown"
	}
	return request{limit: limit, attributes: Attributes{Stage: stage}}, nil
}

func decodeReportDates(in apix.Input) (request, *apix.Error) {
	limit, refusal := queryLimit(in, 30, 1, 90, false)
	return request{limit: limit}, refusal
}

func queryLimit(in apix.Input, fallback, low, high int, clamp bool) (int, *apix.Error) {
	raw := query(in, "limit")
	if raw == "" && len(in.Query("limit")) == 0 {
		return fallback, nil
	}
	n, err := strconv.Atoi(raw)
	switch {
	case err != nil:
		return 0, validationError("query", "limit", "int_parsing", "Input should be a valid integer, unable to parse string as an integer", raw, nil)
	case n > high:
		return 0, validationError("query", "limit", "less_than_equal", "Input should be less than or equal to "+strconv.Itoa(high), raw, map[string]any{"le": high})
	case n < low && !clamp:
		return 0, validationError("query", "limit", "greater_than_equal", "Input should be greater than or equal to "+strconv.Itoa(low), raw, map[string]any{"ge": low})
	}
	return max(low, n), nil
}

func reportDate(input string) (string, *apix.Error) {
	if date, err := time.Parse("2006-1-2", input); err == nil && len(input) >= 8 {
		return date.Format(time.DateOnly), nil
	}
	return "", fault(400, apix.ReasonInvalidRequest, "date must be YYYY-MM-DD")
}

func decodeReport(in apix.Input) (request, *apix.Error) {
	date, refusal := reportDate(in.Path("report_date"))
	return request{attributes: Attributes{ReportDate: date}}, refusal
}

func decodeCase(in apix.Input) (request, *apix.Error) {
	ref := in.Path("case_ref")
	if _, ok := ParseTarget(ref); !ok || strings.Contains(ref, "@") {
		return request{}, missing("Case not found")
	}
	return request{attributes: Attributes{TargetSource: "case_ref", CaseRef: ref}}, nil
}

func decodeContext(in apix.Input) (request, *apix.Error) {
	event := in.Path("event_id")
	if _, ok := ParseTarget(event); !ok || strings.Contains(event, "@") {
		return request{}, missing("No feedback event")
	}
	date := query(in, "report_date")
	if date != "" {
		var refusal *apix.Error
		date, refusal = reportDate(date)
		if refusal != nil {
			return request{}, refusal
		}
	}
	return request{attributes: Attributes{TargetSource: "feedback_event", EventID: event, ReportDate: date}}, nil
}

func decodeTicket(in apix.Input) (request, *apix.Error) {
	ticket := in.Path("ticket")
	if len(ticket) != 12 || !allIn(ticket, "0123456789ABCDEF") {
		return request{}, missing("Ticket not found")
	}
	return request{attributes: Attributes{TargetSource: "diagnostics_ticket", TicketID: ticket}}, nil
}

func allIn(value, alphabet string) bool {
	return !strings.ContainsFunc(value, func(r rune) bool { return !strings.ContainsRune(alphabet, r) })
}

func decodeChunk(in apix.Input) (request, *apix.Error) {
	var input struct {
		UID    string  `json:"uid"`
		Window *int64  `json:"window"`
		After  *string `json:"after"`
	}
	decoder := json.NewDecoder(bytes.NewReader(in.Body))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&input); err != nil || decoder.Decode(new(any)) != io.EOF {
		return request{}, invalid("Invalid recording diagnostics lookup")
	}
	uid, ok := ParseTarget(input.UID)
	if !ok && input.UID == "" {
		return request{}, validationError("body", "uid", "string_too_short", "String should have at least 1 character", input.UID, map[string]any{"min_length": 1})
	}
	if utf8.RuneCountInString(input.UID) > 128 {
		return request{}, validationError("body", "uid", "string_too_long", "String should have at most 128 characters", input.UID, map[string]any{"max_length": 128})
	}
	if !ok || !allIn(input.UID, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-") {
		const pattern = "^[A-Za-z0-9_-]+$"
		return request{}, validationError("body", "uid", "string_pattern_mismatch", "String should match pattern '"+pattern+"'", input.UID, map[string]any{"pattern": pattern})
	}
	const maxWindow = 2147483647
	switch {
	case input.Window == nil:
		return request{}, validationError("body", "window", "missing", "Field required", nil, nil)
	case *input.Window < 0:
		return request{}, validationError("body", "window", "greater_than_equal", "Input should be greater than or equal to 0", *input.Window, map[string]any{"ge": 0})
	case *input.Window > maxWindow:
		return request{}, validationError("body", "window", "less_than_equal", "Input should be less than or equal to 2147483647", *input.Window, map[string]any{"le": maxWindow})
	case input.After != nil && !digest(*input.After):
		const pattern = "^[0-9a-f]{64}$"
		return request{}, validationError("body", "after", "string_pattern_mismatch", "String should match pattern '"+pattern+"'", *input.After, map[string]any{"pattern": pattern})
	}
	chunk := ChunkQuery{Window: int32(*input.Window)}
	if input.After != nil {
		chunk.After = *input.After
	}
	return request{target: uid, chunk: chunk, attributes: Attributes{Window: strconv.Itoa(int(*input.Window))}}, nil
}

func digest(value string) bool {
	if len(value) != 64 || strings.ToLower(value) != value {
		return false
	}
	_, err := hex.DecodeString(value)
	return err == nil
}

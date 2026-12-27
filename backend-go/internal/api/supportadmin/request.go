package supportadmin

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"regexp"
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

type issue struct {
	Type    string         `json:"type"`
	Loc     []any          `json:"loc"`
	Msg     string         `json:"msg"`
	Input   any            `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}

func validationError(source, field, kind, msg string, input any, bounds map[string]any) *apix.Error {
	return fault(422, apix.ReasonInvalidRequest, []issue{{kind, []any{source, field}, msg, input, bounds}})
}

func requiredQuery(in apix.Input, keys ...string) *apix.Error {
	var missing []apix.Issue
	for _, key := range keys {
		if len(in.Query(key)) == 0 {
			missing = append(missing, apix.Issue{Type: "missing", Loc: []any{"query", key}, Msg: "Field required"})
		}
	}
	if len(missing) > 0 {
		return apix.Invalid(missing...)
	}
	return nil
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
	if refusal := requiredQuery(in, "email"); refusal != nil {
		return request{}, refusal
	}
	return lookupEmail(in)
}

func lookupEmail(in apix.Input) (request, *apix.Error) {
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
	if refusal := requiredQuery(in, "email", "from", "to"); refusal != nil {
		return request{}, refusal
	}
	req, refusal := lookupEmail(in)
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
	limit, refusal := queryLimit(in, 50, 200, true)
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
	limit, refusal := queryLimit(in, 30, 90, false)
	return request{limit: limit}, refusal
}

var groupedLimit = regexp.MustCompile(`^[+-]?[0-9]+(_[0-9]+)+$`)

func queryLimit(in apix.Input, fallback, high int, clamp bool) (int, *apix.Error) {
	const low = 1
	raw := query(in, "limit")
	if raw == "" && len(in.Query("limit")) == 0 {
		return fallback, nil
	}
	value := strings.TrimSpace(raw)
	if whole, fraction, ok := strings.Cut(value, "."); ok && fraction != "" && strings.Trim(fraction, "0") == "" {
		value = whole
	}
	if groupedLimit.MatchString(value) {
		value = strings.ReplaceAll(value, "_", "")
	}
	n, err := strconv.Atoi(value)
	switch {
	case err != nil && !errors.Is(err, strconv.ErrRange):
		return 0, validationError("query", "limit", "int_parsing", "Input should be a valid integer, unable to parse string as an integer", raw, nil)
	case n > high:
		return 0, validationError("query", "limit", "less_than_equal", "Input should be less than or equal to "+strconv.Itoa(high), raw, map[string]any{"le": high})
	case n < low && !clamp:
		return 0, validationError("query", "limit", "greater_than_equal", "Input should be greater than or equal to "+strconv.Itoa(low), raw, map[string]any{"ge": low})
	}
	return max(low, n), nil
}

func reportDate(input string) (string, *apix.Error) {
	if date, err := time.Parse("2006-1-2", input); err == nil && date.Year() > 0 {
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

func chunkBody(in apix.Input) (map[string]any, *apix.Error) {
	var body any
	if len(in.Body) > 0 {
		decoder := json.NewDecoder(bytes.NewReader(in.Body))
		decoder.UseNumber()
		if err := decoder.Decode(&body); err != nil || !json.Valid(in.Body) {
			if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
				return nil, apix.BadJSON(syntax.Offset - 1)
			}
			return nil, apix.BadJSON(decoder.InputOffset())
		}
	}
	if body == nil {
		return nil, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "missing", Msg: "Field required"})
	}
	input, ok := body.(map[string]any)
	if !ok {
		return nil, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "model_attributes_type", Msg: "Input should be a valid dictionary or object to extract fields from", Input: body})
	}
	return input, nil
}

func decodeChunk(in apix.Input) (request, *apix.Error) {
	input, refusal := chunkBody(in)
	if refusal != nil {
		return request{}, refusal
	}
	var issues []issue
	add := func(field, kind, msg string, bounds map[string]any) {
		value, present := input[field]
		if !present {
			value = input
		}
		issues = append(issues, issue{kind, []any{"body", field}, msg, value, bounds})
	}
	raw, present := input["uid"]
	name, isString := raw.(string)
	uid, valid := ParseTarget(name)
	switch {
	case !present:
		add("uid", "missing", "Field required", nil)
	case !isString:
		add("uid", "string_type", "Input should be a valid string", nil)
	case name == "":
		add("uid", "string_too_short", "String should have at least 1 character", map[string]any{"min_length": 1})
	case utf8.RuneCountInString(name) > 128:
		add("uid", "string_too_long", "String should have at most 128 characters", map[string]any{"max_length": 128})
	case !valid || !allIn(name, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"):
		const pattern = "^[A-Za-z0-9_-]+$"
		add("uid", "string_pattern_mismatch", "String should match pattern '"+pattern+"'", map[string]any{"pattern": pattern})
	}
	raw, present = input["window"]
	number, isNumber := raw.(json.Number)
	window, parseErr := number.Int64()
	var count int32
	switch {
	case !present:
		add("window", "missing", "Field required", nil)
	case !isNumber || (parseErr != nil && !errors.Is(parseErr, strconv.ErrRange)):
		add("window", "int_type", "Input should be a valid integer", nil)
	case window < 0:
		add("window", "greater_than_equal", "Input should be greater than or equal to 0", map[string]any{"ge": 0})
	case window > 2147483647:
		add("window", "less_than_equal", "Input should be less than or equal to 2147483647", map[string]any{"le": 2147483647})
	default:
		count = int32(window)
	}
	rawAfter, isString := input["after"].(string)
	after, valid := ParseChunkCursor(rawAfter)
	if input["after"] != nil {
		if !isString {
			add("after", "string_type", "Input should be a valid string", nil)
		} else if !valid {
			const pattern = "^[0-9a-f]{64}$"
			add("after", "string_pattern_mismatch", "String should match pattern '"+pattern+"'", map[string]any{"pattern": pattern})
		}
	}
	for _, key := range extraFields(input, in.Body) {
		add(key, "extra_forbidden", "Extra inputs are not permitted", nil)
	}
	if len(issues) > 0 {
		return request{}, fault(422, apix.ReasonInvalidRequest, issues)
	}
	return request{target: uid, chunk: ChunkQuery{Window: count, After: after}, attributes: Attributes{Window: strconv.FormatInt(window, 10)}}, nil
}

func digest(value string) bool {
	if len(value) != 64 || strings.ToLower(value) != value {
		return false
	}
	_, err := hex.DecodeString(value)
	return err == nil
}

// FastAPI emits extra fields in request order after the schema errors.
// The second pass is needed only for an otherwise valid JSON object with extras.
func extraFields(input map[string]any, body []byte) []string {
	extra := make(map[string]bool)
	for key := range input {
		if key != "uid" && key != "window" && key != "after" {
			extra[key] = true
		}
	}
	if len(extra) == 0 {
		return nil
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	if _, err := decoder.Token(); err != nil {
		return nil
	}
	var keys []string
	for decoder.More() {
		token, err := decoder.Token()
		if err != nil {
			return keys
		}
		key, ok := token.(string)
		if ok && extra[key] {
			keys = append(keys, key)
			delete(extra, key)
		}
		if err := decoder.Decode(new(json.RawMessage)); err != nil {
			return keys
		}
	}
	return keys
}

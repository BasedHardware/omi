package adminopstail

import (
	"encoding/json"
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func field(raw string) string {
	var b strings.Builder
	for i := 0; i < len(raw); i++ {
		if raw[i] == '%' && i+2 < len(raw) {
			if v, err := strconv.ParseUint(raw[i+1:i+3], 16, 8); err == nil {
				b.WriteByte(byte(v))
				i += 2
				continue
			}
		}
		b.WriteByte(raw[i])
	}
	return strings.TrimSpace(string([]rune(b.String())))
}

func (q *request) supportInput(in apix.Input) *apix.Error {
	for _, h := range []struct {
		name  string
		limit int
		dest  *string
	}{
		{"X-Support-Ticket", 128, &q.Ticket},
		{"X-Support-Actor", 200, &q.Actor},
		{"X-Support-Reason", 300, &q.Reason},
		{"X-Support-Agent", 128, &q.Agent},
	} {
		raw := in.Header(h.name)
		if h.name == "X-Support-Agent" && strings.TrimSpace(raw) == "" {
			q.Agent = "omi-support-bot"
			continue
		}
		value := field(raw)
		if value == "" {
			return fault(422, h.name+" is required")
		}
		if utf8.RuneCountInString(value) > h.limit || strings.ContainsAny(value, "\r\n") {
			return fault(422, fmt.Sprintf("%s must be one line of at most %d characters", h.name, h.limit))
		}
		*h.dest = value
	}
	q.Command = map[string]string{
		"resolveAccount": "account resolve", "dossier": "account dossier", "trace": "trace", "conversation": "conversation show",
		"listHolds": "hold list", "holdStatus": "hold status", "place": "hold place", "release": "hold release",
		"retention": "retention check", "credits": "transcription-credit status", "grant": "transcription-credit grant",
		"revoke": "transcription-credit revoke", "exportAccount": "dsar export", "uploads": "held-uploads status", "cancel": "held-uploads cancel",
	}[q.name]
	if q.name == "revoke" || q.name == "grant" {
		return q.decodeCredit(in.Body)
	}
	if q.method == "POST" {
		return q.commandInput(in.Body)
	}
	return q.readInput(in)
}

func (q *request) readInput(in apix.Input) *apix.Error {
	switch q.name {
	case "resolveAccount":
		raw, issues := apix.QueryString(in, "email")
		if len(issues) != 0 {
			return apix.Invalid(issues...)
		}
		q.email = strings.ToLower(strings.TrimSpace(raw))
		if !regexp.MustCompile(`^[^\s@,*]+@[^\s@,*]+\.[^\s@,*]+$`).MatchString(q.email) {
			return fault(422, "A single exact email is required")
		}
	case "trace":
		return q.traceInput(in)
	case "conversation":
		consent, issues := apix.QueryBool(in, "customer_consent")
		if len(issues) > 0 && len(in.Query("customer_consent")) > 0 {
			return invalid()
		}
		if !consent {
			return fault(403, "customer_consent=true is required: the customer must ask for this read")
		}
		q.Consent = true
		q.Conversation = strings.TrimSpace(in.Path("conversation_id"))
		if !validID(q.Conversation, 200) {
			return invalid()
		}
	default:
		return q.statusInput(in)
	}
	return nil
}
func (q *request) statusInput(in apix.Input) *apix.Error {
	switch q.name {
	case "retention":
		return q.retentionInput(in)
	case "credits":
		q.credit.Namespace = "batch_pipeline_prod"
		if len(in.Query("namespace")) > 0 {
			q.credit.Namespace = query(in, "namespace")
		}
		if utf8.RuneCountInString(q.credit.Namespace) > 64 {
			return apix.Invalid(apix.Issue{Type: "string_too_long", Loc: []any{"query", "namespace"}, Msg: "String should have at most 64 characters", Input: q.credit.Namespace, Context: Object{"max_length": 64}})
		}
	case "listHolds":
		if len(in.Query("all")) > 0 {
			all, issues := apix.QueryBool(in, "all")
			if len(issues) > 0 {
				return apix.Invalid(issues...)
			}
			q.all = all
		}
	}
	return nil
}

func (q *request) commandInput(body []byte) *apix.Error {
	var fields map[string]json.RawMessage
	if !strict(body, &fields) {
		return invalid()
	}
	if v, ok := fields["apply"]; ok {
		if string(v) == "null" || json.Unmarshal(v, &q.Apply) != nil {
			return invalid()
		}
		delete(fields, "apply")
	}
	if v, ok := fields["approval_id"]; ok {
		if json.Unmarshal(v, &q.Approval) != nil || len(q.Approval) > 200 {
			return invalid()
		}
		q.Approval = strings.TrimSpace(q.Approval)
		delete(fields, "approval_id")
	}
	if q.Apply && q.name != "place" && q.Approval == "" {
		return fault(422, "approval_id is required when apply is true")
	}
	data, err := json.Marshal(fields)
	if err != nil {
		return invalid()
	}
	return q.options(data)
}

func (q *request) options(body []byte) *apix.Error {
	switch q.name {
	case "place":
		var v struct {
			Review string `json:"review_by"`
		}
		if !strict(body, &v) {
			return invalid()
		}
		q.reviewBy = v.Review
	case "release":
		if !strict(body, &struct{}{}) {
			return invalid()
		}
	case "exportAccount":
		q.export = ExportOptions{Days: 7, Audio: true}
		if !strict(body, &q.export) || q.export.Days < 1 || q.export.Days > 7 || len(q.export.Note) > 200 {
			return invalid()
		}
		q.export.Note = strings.TrimSpace(q.export.Note)
		if q.export.Note == "" {
			return invalid()
		}
	case "cancel":
		return q.cancellation(body)
	}
	return nil
}

func (q *request) cancellation(body []byte) *apix.Error {
	c := &q.cancel
	if !strict(body, c) || len(c.Jobs) > 50 || c.All == (len(c.Jobs) > 0) || c.All && c.Expected == nil || c.Expected != nil && *c.Expected < 0 {
		return invalid()
	}
	for i, id := range c.Jobs {
		c.Jobs[i] = strings.TrimSpace(id)
	}
	slices.Sort(c.Jobs)
	c.Jobs = slices.DeleteFunc(slices.Compact(c.Jobs), func(s string) bool { return s == "" })
	if !c.All && len(c.Jobs) == 0 {
		return invalid()
	}
	return nil
}

func (q *request) traceInput(in apix.Input) *apix.Error {
	from, first := apix.QueryString(in, "from")
	to, last := apix.QueryString(in, "to")
	if len(first)+len(last) > 0 {
		return apix.Invalid(append(first, last...)...)
	}
	naive := false
	for _, item := range []struct {
		raw  string
		dest *time.Time
	}{{from, &q.from}, {to, &q.to}} {
		parsed, ok := false, false
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05-0700", time.DateOnly, "2006-01-02T15:04", "2006-01-02T15:04:05"} {
			if stamp, err := time.Parse(layout, strings.Replace(item.raw, " ", "T", 1)); err == nil {
				*item.dest = stamp.UTC()
				parsed = true
				ok = strings.Contains(layout, "07")
				break
			}
		}
		if !parsed {
			return fault(422, "ISO-8601 timestamps are required")
		}
		naive = naive || !ok
	}
	if naive {
		return fault(422, "Timezone-aware timestamps are required")
	}
	if !q.to.After(q.from) || q.to.Sub(q.from) > 7*24*time.Hour {
		return fault(422, "Window must be greater than zero and at most 7 days")
	}
	return nil
}

func (q *request) retentionInput(in apix.Input) *apix.Error {
	q.Conversation, q.month = query(in, "conversation"), query(in, "month")
	q.monthPresent, q.conversationPresent = len(in.Query("month")) > 0, len(in.Query("conversation")) > 0
	var issues []apix.Issue
	for _, f := range []struct {
		name, value string
		limit       int
	}{{"conversation", q.Conversation, 200}, {"month", q.month, 7}} {
		if utf8.RuneCountInString(f.value) > f.limit {
			issues = append(issues, apix.Issue{Type: "string_too_long", Loc: []any{"query", f.name}, Msg: fmt.Sprintf("String should have at most %d characters", f.limit), Input: f.value, Context: Object{"max_length": f.limit}})
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	if q.month == "" && q.Conversation == "" {
		return fault(422, "conversation or month (YYYY-MM) is required")
	}
	if t, err := time.Parse("2006-1", q.month); q.month != "" && (err != nil || t.Year() == 0) {
		return fault(422, "month must be YYYY-MM")
	}
	return nil
}

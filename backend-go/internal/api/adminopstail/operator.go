package adminopstail

import (
	"encoding/json"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func field(raw string, limit int) string {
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
	s := strings.TrimSpace(b.String())
	if !utf8.ValidString(s) || utf8.RuneCountInString(s) > limit || strings.ContainsAny(s, "\r\n") {
		return ""
	}
	return s
}

func (q *request) supportInput(in apix.Input) *apix.Error {
	q.Actor = field(in.Header("X-Support-Actor"), 200)
	q.Reason = field(in.Header("X-Support-Reason"), 300)
	q.Ticket = field(in.Header("X-Support-Ticket"), 128)
	q.Agent = field(in.Header("X-Support-Agent"), 128)
	if strings.TrimSpace(in.Header("X-Support-Agent")) == "" {
		q.Agent = "omi-support-bot"
	}
	if q.Agent == "" || q.Actor == "" || q.Ticket == "" || q.Reason == "" {
		return invalid()
	}
	q.Command = map[string]string{
		"resolveAccount": "account resolve", "dossier": "account dossier", "trace": "trace", "conversation": "conversation show",
		"listHolds": "hold list", "holdStatus": "hold status", "place": "hold place", "release": "hold release",
		"retention": "retention check", "credits": "transcription-credit status", "grant": "transcription-credit grant",
		"revoke": "transcription-credit revoke", "exportAccount": "dsar export", "uploads": "held-uploads status", "cancel": "held-uploads cancel",
	}[q.name]
	if q.method == "POST" {
		return q.commandInput(in.Body)
	}
	return q.readInput(in)
}

func (q *request) readInput(in apix.Input) *apix.Error {
	switch q.name {
	case "resolveAccount":
		q.email = strings.ToLower(strings.TrimSpace(query(in, "email")))
		if !regexp.MustCompile(`^[^\s@,*]+@[^\s@,*]+\.[^\s@,*]+$`).MatchString(q.email) {
			return invalid()
		}
	case "trace":
		a, err := time.Parse(time.RFC3339Nano, query(in, "from"))
		b, endErr := time.Parse(time.RFC3339Nano, query(in, "to"))
		if err != nil || endErr != nil || !b.After(a) || b.Sub(a) > 7*24*time.Hour {
			return invalid()
		}
		q.from, q.to = a.UTC(), b.UTC()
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
		q.Conversation, q.month = query(in, "conversation"), query(in, "month")
		if q.month == "" && q.Conversation == "" || len(q.Conversation) > 200 {
			return invalid()
		}
		if _, err := time.Parse("2006-01", q.month); q.month != "" && err != nil {
			return invalid()
		}
	case "credits":
		q.credit.Namespace = "batch_pipeline_prod"
		if len(in.Query("namespace")) > 0 {
			q.credit.Namespace = query(in, "namespace")
		}
		if len(q.credit.Namespace) > 64 {
			return invalid()
		}
	case "listHolds":
		if len(in.Query("all")) > 0 {
			all, issues := apix.QueryBool(in, "all")
			if len(issues) > 0 {
				return invalid()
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
	case "grant":
		q.credit = CreditOptions{Days: 30, Namespace: "batch_pipeline_prod"}
		if !strict(body, &q.credit) || q.credit.GrantID != "" || (q.credit.Hours == nil) == (q.credit.Seconds == nil) {
			return invalid()
		}
	case "revoke":
		var v struct {
			GrantID string `json:"grant_id"`
		}
		if !strict(body, &v) || !validID(v.GrantID, 200) {
			return invalid()
		}
		q.credit.GrantID = v.GrantID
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

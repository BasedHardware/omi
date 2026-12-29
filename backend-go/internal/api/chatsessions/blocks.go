package chatsessions

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Subject field order is part of the Python model_dump_json digest.
// Subject identifies an entity referenced by a journal block.
type Subject struct {
	Kind string `json:"kind"`
	ID   string `json:"id"`
}

type option struct {
	ID     string `json:"option_id"`
	Label  string `json:"label"`
	Answer string `json:"prepared_answer"`
	Defer  flag   `json:"defer"`
}

type sequence struct {
	ID   string  `json:"sequence_id"`
	Step integer `json:"step"`
}

type question struct {
	Type    string    `json:"type"`
	ID      string    `json:"question_id"`
	Text    string    `json:"text"`
	Subject Subject   `json:"subject"`
	Options []option  `json:"options"`
	Cold    *sequence `json:"cold_start_sequence,omitempty"`
}

type item struct {
	ID       string  `json:"memory_id"`
	Content  *string `json:"content"`
	Category string  `json:"category"`
}

type action struct {
	Description string  `json:"description"`
	Task        *string `json:"task_id,omitempty"`
}

var stablePattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`)

func stable(s string) bool { return stablePattern.MatchString(s) }

func bounded(s string, n int) bool { return s != "" && length(s) <= n }

func (q question) valid() bool {
	if q.Type != "questionCard" || !stable(q.ID) || !bounded(q.Text, 300) || !stable(q.Subject.ID) || len(q.Options) < 1 || len(q.Options) > 4 {
		return false
	}
	switch q.Subject.Kind {
	case "cold_start":
		if q.Cold == nil || q.Cold.ID != q.Subject.ID || q.Cold.Step != 1 {
			return false
		}
	case "task", "goal", "capture":
		if q.Cold != nil {
			return false
		}
	default:
		return false
	}
	seen := map[string]bool{}
	deferred := flag(false)
	for _, o := range q.Options {
		if !stable(o.ID) || seen[o.ID] || !bounded(o.Label, 80) || !bounded(o.Answer, 500) || bool(deferred && o.Defer) {
			return false
		}
		seen[o.ID] = true
		deferred = deferred || o.Defer
	}
	return true
}

type block struct {
	data any
	refs []Subject
}

func parseBlock(raw json.RawMessage) (block, bool) {
	var tag struct {
		Type string `json:"type"`
	}
	if !decode(raw, &tag, false) {
		return block{}, false
	}
	switch tag.Type {
	case "questionCard":
		var q question
		ok := decode(raw, &q, true) && q.valid()
		return block{q, []Subject{q.Subject}}, ok
	case "memoryReviewCard":
		return review(raw)
	case "conversationLink":
		return conversation(raw)
	case "taskCard", "goalLink", "captureLink", "memoryLink":
		return link(raw, tag.Type)
	}
	return block{}, false
}

func nullIn(raw []byte, key, field string) bool {
	var data map[string]any
	if !decode(raw, &data, false) {
		return true
	}
	list, ok := data[key].([]any)
	if !ok {
		return true
	}
	for _, v := range list {
		m, valid := v.(map[string]any)
		if !valid {
			return true
		}
		if value, ok := m[field]; ok && value == nil {
			return true
		}
	}
	return false
}

func link(raw []byte, tag string) (block, bool) {
	var data struct {
		Type         string   `json:"type"`
		Task         string   `json:"task_id,omitempty"`
		Goal         string   `json:"goal_id,omitempty"`
		Conversation string   `json:"conversation_id,omitempty"`
		Memory       string   `json:"memory_id,omitempty"`
		Moment       *integer `json:"moment_timestamp_ms,omitempty"`
		Summary      string   `json:"summary,omitempty"`
	}
	var fields map[string]any
	if !decode(raw, &data, true) || !decode(raw, &fields, false) {
		return block{}, false
	}
	ref := map[string]Subject{"taskCard": {"task", data.Task}, "goalLink": {"goal", data.Goal}, "captureLink": {"capture", data.Conversation}, "memoryLink": {"memory", data.Memory}}[tag]
	count := 3
	if tag == "taskCard" {
		count = 2
	} else if !bounded(data.Summary, 200) {
		return block{}, false
	}
	if _, ok := fields["moment_timestamp_ms"]; ok && tag == "captureLink" {
		count++
	}
	return block{data, []Subject{ref}}, stable(ref.ID) && len(fields) == count && (data.Moment == nil || *data.Moment >= 0)
}

func conversation(raw []byte) (block, bool) {
	var data struct {
		Type    string   `json:"type"`
		ID      string   `json:"conversation_id"`
		Summary string   `json:"summary"`
		Actions []action `json:"recommended_action_items"`
	}
	data.Actions = []action{}
	if !decode(raw, &data, true) || !stable(data.ID) || !bounded(data.Summary, 200) || data.Actions == nil || len(data.Actions) > 8 {
		return block{}, false
	}
	for _, a := range data.Actions {
		if !bounded(a.Description, 300) || a.Task != nil && !stable(*a.Task) {
			return block{}, false
		}
	}
	return block{data, []Subject{{"conversation", data.ID}}}, true
}

func review(raw []byte) (block, bool) {
	var data struct {
		Type    string `json:"type"`
		Summary string `json:"summary_id"`
		Date    string `json:"date"`
		Items   []item `json:"items"`
	}
	if !decode(raw, &data, true) || hasNull(raw, "summary_id", "date") || nullIn(raw, "items", "category") || length(data.Summary) > 128 || length(data.Date) > 32 || len(data.Items) < 1 || len(data.Items) > 8 {
		return block{}, false
	}
	b := block{data: data}
	for _, i := range data.Items {
		if !stable(i.ID) || i.Content == nil || length(*i.Content) > 1000 || length(i.Category) > 64 {
			return block{}, false
		}
		b.refs = append(b.refs, Subject{"memory", i.ID})
	}
	return b, true
}

// CanonicalJSON matches Python's compact, non-ASCII-escaped chat hashes.
func CanonicalJSON(data any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(data); err != nil {
		return nil, err
	}
	// encoding/json always escapes line and paragraph separators. Preserve
	// escaped backslashes in literal sequences while restoring those runes.
	raw := bytes.TrimSuffix(buf.Bytes(), []byte{'\n'})
	var canonical bytes.Buffer
	for i := 0; i < len(raw); i++ {
		if raw[i] == '\\' && i+1 < len(raw) {
			if bytes.HasPrefix(raw[i:], []byte("\\u2028")) || bytes.HasPrefix(raw[i:], []byte("\\u2029")) {
				canonical.WriteRune('\u2028' + rune(raw[i+5]-'8'))
				i += 5
				continue
			}
			canonical.WriteByte(raw[i])
			i++
		}
		canonical.WriteByte(raw[i])
	}
	return canonical.Bytes(), nil
}

type flag bool

func (v *flag) UnmarshalJSON(raw []byte) error {
	switch strings.ToLower(scalar(raw)) {
	case "true", "t", "yes", "y", "1", "on":
		*v = true
	case "false", "f", "no", "n", "0", "off":
		*v = false
	default:
		return errors.New("invalid boolean")
	}
	return nil
}

type integer int64

func (v *integer) UnmarshalJSON(raw []byte) error {
	s := strings.TrimSpace(scalar(raw))
	switch string(raw) {
	case "true":
		s = "1"
	case "false":
		s = "0"
	}
	whole, frac, dot := strings.Cut(s, ".")
	if dot && (frac == "" || strings.Trim(frac, "0") != "") {
		return errors.New("expected integer")
	}
	n, err := strconv.ParseInt(whole, 10, 64)
	if err != nil {
		return err
	}
	*v = integer(n)
	return nil
}

func scalar(raw []byte) string {
	if len(raw) > 0 && raw[0] == '"' {
		var s string
		if json.Unmarshal(raw, &s) == nil {
			return s
		}
	}
	return string(raw)
}

// Every validation model uses lower-case ASCII keys. DisallowUnknownFields
// still folds case, even for nested structs, so check the decoded keys too.
func exactKeys(value any) bool {
	switch v := value.(type) {
	case map[string]any:
		for name, child := range v {
			if !modelKey.MatchString(name) || !exactKeys(child) {
				return false
			}
		}
	case []any:
		for _, child := range v {
			if !exactKeys(child) {
				return false
			}
		}
	}
	return true
}

var modelKey = regexp.MustCompile(`^[a-z_]+$`)

func decode(data []byte, dst any, strict bool) bool {
	d := json.NewDecoder(bytes.NewReader(data))
	if strict {
		d.DisallowUnknownFields()
	}
	d.UseNumber()
	return utf8.Valid(data) && d.Decode(dst) == nil && d.Decode(new(any)) == io.EOF
}

func length(s string) int { return utf8.RuneCountInString(s) }

func hasNull(body []byte, keys ...string) bool {
	var m map[string]any
	if !decode(body, &m, false) || m == nil {
		return true
	}
	for _, key := range keys {
		if v, ok := m[key]; ok && v == nil {
			return true
		}
	}
	return false
}

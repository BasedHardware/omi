package rules

import (
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
)

// ErrMalformed means a stored row cannot be shown: a required field is missing or a field
// holds a value outside its type. A list skips such a row; a single-item read fails.
var ErrMalformed = errors.New("action item: stored row is malformed")

// Item is an action item as a client sees it: the response projection of a normalized row.
// A nil pointer is JSON null.
type Item struct {
	ID                 string
	TaskID             string
	ReminderOrigin     map[string]any
	CreationReceipt    map[string]any
	Description        string
	Status             string
	Completed          bool
	GoalID             *string
	WorkstreamID       *string
	Owner              string
	Due                *Due
	DueAt              *time.Time
	DueConfidence      *float64
	Source             string
	Provenance         []Evidence
	Priority           *string
	SortOrder          int64
	IndentLevel        int64
	RecurrenceRule     *string
	RecurrenceParentID *string
	CreatedAt          *time.Time
	UpdatedAt          *time.Time
	CompletedAt        *time.Time
	SupersededBy       *string
	ConversationID     *string
	IsLocked           bool
	Exported           bool
	ExportDate         *time.Time
	ExportPlatform     *string
	AppleReminderID    *string
}

// Project builds the client view of a row that Normalize has prepared. It returns
// ErrMalformed when the row cannot satisfy the response contract.
func Project(id string, f Fields) (Item, error) {
	p := projector{f: f}
	item := Item{
		ID:                 id,
		TaskID:             id,
		Description:        p.text(FieldDescription),
		Status:             p.status(),
		Completed:          p.flag(FieldCompleted),
		GoalID:             p.stableID(FieldGoalID),
		WorkstreamID:       p.stableID(FieldWorkstreamID),
		Owner:              p.oneOf(FieldOwner, DefaultOwner, "user", "other", "unknown"),
		DueAt:              p.instant(FieldDueAt),
		DueConfidence:      p.confidence(),
		Source:             p.textOr(FieldSource, DefaultSource),
		Priority:           p.optionalOneOf(FieldPriority, "high", "medium", "low"),
		SortOrder:          p.integer(FieldSortOrder),
		IndentLevel:        p.integer(FieldIndentLevel),
		RecurrenceRule:     p.optionalText(FieldRecurrenceRule),
		RecurrenceParentID: p.stableID(FieldRecurrenceParentID),
		CreatedAt:          p.instant(FieldCreatedAt),
		UpdatedAt:          p.instant(FieldUpdatedAt),
		CompletedAt:        p.instant(FieldCompletedAt),
		SupersededBy:       p.stableID(FieldSupersededBy),
		ConversationID:     p.optionalText(FieldConversationID),
		IsLocked:           p.flag(FieldIsLocked),
		Exported:           p.flag(FieldExported),
		ExportDate:         p.instant(FieldExportDate),
		ExportPlatform:     p.optionalText(FieldExportPlatform),
		AppleReminderID:    p.optionalText(FieldAppleReminderID),
		ReminderOrigin:     p.object(FieldReminderOrigin),
		CreationReceipt:    p.object(FieldCreationReceipt),
	}
	if !StableID(id) {
		p.bad = true
	}
	if taskID := p.stableID(FieldTaskID); taskID != nil {
		item.TaskID = *taskID
	}
	item.Due = p.due()
	item.Provenance = p.provenance()
	if p.bad {
		return Item{}, ErrMalformed
	}
	return item, nil
}

// StableID reports whether s is an id the task contracts accept: 1 to 128 characters,
// starting with a letter or digit, then letters, digits, dot, underscore, colon or hyphen.
func StableID(s string) bool {
	if s == "" || len(s) > 128 {
		return false
	}
	for i, r := range s {
		alnum := r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9'
		if alnum {
			continue
		}
		if i == 0 {
			return false
		}
		switch r {
		case '.', '_', ':', '-':
		default:
			return false
		}
	}
	return true
}

// projector reads typed values out of a row and remembers whether any was unusable.
type projector struct {
	f   Fields
	bad bool
}

func (p *projector) text(name string) string {
	s, ok := p.f[name].(string)
	if !ok {
		p.bad = true
	}
	return s
}

func (p *projector) textOr(name, fallback string) string {
	if p.f[name] == nil {
		return fallback
	}
	return p.text(name)
}

func (p *projector) optionalText(name string) *string {
	if p.f[name] == nil {
		return nil
	}
	s := p.text(name)
	return &s
}

func (p *projector) stableID(name string) *string {
	s := p.optionalText(name)
	if s != nil && !StableID(*s) {
		p.bad = true
	}
	return s
}

func (p *projector) status() string {
	if _, present := p.f[FieldStatus]; !present {
		return statusFor(p.flag(FieldCompleted))
	}
	return p.oneOfRequired(FieldStatus, StatusActive, StatusCompleted, StatusCancelled, StatusSuperseded)
}

func (p *projector) oneOfRequired(name string, allowed ...string) string {
	s := p.text(name)
	if !slices.Contains(allowed, s) {
		p.bad = true
	}
	return s
}

func (p *projector) oneOf(name, fallback string, allowed ...string) string {
	if p.f[name] == nil {
		return fallback
	}
	return p.oneOfRequired(name, allowed...)
}

func (p *projector) optionalOneOf(name string, allowed ...string) *string {
	if p.f[name] == nil {
		return nil
	}
	s := p.oneOfRequired(name, allowed...)
	return &s
}

// flag reads a boolean. The response model also accepts the integers 0 and 1.
func (p *projector) flag(name string) bool {
	switch v := p.f[name].(type) {
	case nil:
		return false
	case bool:
		return v
	case int64:
		if v == 0 || v == 1 {
			return v == 1
		}
	case float64:
		if v == 0 || v == 1 {
			return v == 1
		}
	}
	p.bad = true
	return false
}

// integer reads an integer. A float with no fractional part is accepted, as Python does.
func (p *projector) integer(name string) int64 {
	switch v := p.f[name].(type) {
	case nil:
		return 0
	case int64:
		return v
	case string:
		if n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64); err == nil {
			return n
		}
	case float64:
		if v == math.Trunc(v) && !math.IsInf(v, 0) {
			return int64(v)
		}
	}
	p.bad = true
	return 0
}

func (p *projector) number(v any) (float64, bool) {
	switch x := v.(type) {
	case float64:
		return x, !math.IsNaN(x)
	case int64:
		return float64(x), true
	}
	return 0, false
}

func (p *projector) confidence() *float64 {
	if p.f[FieldDueConfidence] == nil {
		return nil
	}
	n, ok := p.number(p.f[FieldDueConfidence])
	if !ok || n < 0 || n > 1 {
		p.bad = true
		return nil
	}
	return &n
}

func (p *projector) instant(name string) *time.Time {
	switch v := p.f[name].(type) {
	case nil:
		return nil
	case time.Time:
		return &v
	case string:
		if t, ok := ParseInstant(v); ok && v != "" {
			return &t
		}
	}
	p.bad = true
	return nil
}

func (p *projector) object(name string) map[string]any {
	switch v := p.f[name].(type) {
	case nil:
		return nil
	case map[string]any:
		return v
	}
	p.bad = true
	return nil
}

func (p *projector) due() *Due {
	raw := p.object(FieldDue)
	if raw == nil {
		return nil
	}
	due, err := ParseDue(raw)
	if err != nil {
		p.bad = true
		return nil
	}
	return &due
}

func (p *projector) provenance() []Evidence {
	out := []Evidence{}
	switch rows := p.f[FieldProvenance].(type) {
	case nil:
	case []any:
		for _, row := range rows {
			fields, ok := row.(map[string]any)
			if !ok {
				p.bad = true
				continue
			}
			evidence, err := ParseEvidence(fields)
			if err != nil {
				p.bad = true
				continue
			}
			out = append(out, evidence)
		}
	default:
		p.bad = true
	}
	return out
}

// TruncateLocked shortens the description of a locked item for a list: the first 70
// characters and an ellipsis when it is longer than that.
func TruncateLocked(item Item) Item {
	if !item.IsLocked {
		return item
	}
	runes := []rune(item.Description)
	if len(runes) > 70 {
		item.Description = string(runes[:70]) + "..."
	}
	return item
}

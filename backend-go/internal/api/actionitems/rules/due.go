package rules

import (
	"errors"
	"math"
	"slices"
	"time"
)

// ErrDue means a due value breaks the due-precision contract.
var ErrDue = errors.New("action item: invalid due")

// ErrEvidence means a provenance entry breaks the evidence contract.
var ErrEvidence = errors.New("action item: invalid evidence reference")

// Due is how precisely a task's due time is known. Kind is one of none, date, instant,
// unresolved. A date due carries a local date and a timezone and no instant; an instant due
// carries an instant and a timezone and no date; the other two carry neither.
type Due struct {
	Kind       string
	Date       *string
	Timezone   *string
	Instant    *time.Time
	Expression *string
	YearBasis  *string
	Reason     *string
}

// ParseDue validates one due value as read from a request body or a stored row.
func ParseDue(raw map[string]any) (Due, error) {
	r := reader{raw: raw, err: ErrDue}
	due := Due{
		Kind:       r.required("kind"),
		Date:       r.optional("date"),
		Timezone:   r.optional("timezone"),
		Instant:    r.instant("instant"),
		Expression: r.optional("expression"),
		YearBasis:  r.optional("year_basis"),
		Reason:     r.optional("reason"),
	}
	r.only("kind", "date", "timezone", "instant", "expression", "year_basis", "reason")
	if r.bad || !dueShapeHolds(due) {
		return Due{}, ErrDue
	}
	return due, nil
}

func dueShapeHolds(d Due) bool {
	if !slices.Contains([]string{"none", "date", "instant", "unresolved"}, d.Kind) {
		return false
	}
	if d.YearBasis != nil && !slices.Contains([]string{"spoken", "source_relative", "next_future_occurrence"}, *d.YearBasis) {
		return false
	}
	if tooLong(d.Expression, 512) || tooLong(d.Reason, 128) {
		return false
	}
	if d.Timezone != nil && *d.Timezone != "" {
		if _, err := time.LoadLocation(*d.Timezone); err != nil {
			return false
		}
	}
	hasZone := d.Timezone != nil && *d.Timezone != ""
	switch d.Kind {
	case "date":
		return d.Date != nil && hasZone && d.Instant == nil && calendarDate(*d.Date)
	case "instant":
		return d.Instant != nil && hasZone && d.Date == nil
	case "unresolved":
		return d.Date == nil && d.Instant == nil && d.Reason != nil && *d.Reason != ""
	default:
		return d.Date == nil && d.Instant == nil
	}
}

func tooLong(s *string, limit int) bool {
	return s != nil && len([]rune(*s)) > limit
}

func calendarDate(s string) bool {
	_, err := time.Parse("2006-01-02", s)
	return err == nil && len(s) == len("2006-01-02")
}

// Stored returns the due value as the document holds it: every key present, null when unset.
func (d Due) Stored() map[string]any {
	return map[string]any{
		"kind": d.Kind, "date": nullable(d.Date), "timezone": nullable(d.Timezone),
		"instant": nullableInstant(d.Instant), "expression": nullable(d.Expression),
		"year_basis": nullable(d.YearBasis), "reason": nullable(d.Reason),
	}
}

func nullable(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}

func nullableInstant(t *time.Time) any {
	if t == nil {
		return nil
	}
	return *t
}

// Evidence is one provenance entry: what a task was derived from.
type Evidence struct {
	Kind                 string
	ID                   string
	Version              *string
	Scope                string
	DeviceID             *string
	ExcerptHash          *string
	TranscriptSegmentIDs []string
	HasSegments          bool
	StartSeconds         *float64
	EndSeconds           *float64
}

// ParseEvidence validates one provenance entry.
func ParseEvidence(raw map[string]any) (Evidence, error) {
	r := reader{raw: raw, err: ErrEvidence}
	e := Evidence{
		Kind:         r.required("kind"),
		ID:           r.required("id"),
		Version:      r.optional("version"),
		Scope:        r.required("scope"),
		DeviceID:     r.optional("device_id"),
		ExcerptHash:  r.optional("excerpt_hash"),
		StartSeconds: r.seconds("start_seconds"),
		EndSeconds:   r.seconds("end_seconds"),
	}
	e.TranscriptSegmentIDs, e.HasSegments = r.ids("transcript_segment_ids")
	r.only("kind", "id", "version", "scope", "device_id", "excerpt_hash", "transcript_segment_ids",
		"start_seconds", "end_seconds")
	if r.bad || !evidenceShapeHolds(e) {
		return Evidence{}, ErrEvidence
	}
	return e, nil
}

func evidenceShapeHolds(e Evidence) bool {
	kinds := []string{"conversation", "memory_item", "workstream_event", "artifact", "chat_message", "local_screen", "external"}
	if !slices.Contains(kinds, e.Kind) || !StableID(e.ID) || tooLong(e.Version, 128) {
		return false
	}
	if e.DeviceID != nil && !StableID(*e.DeviceID) {
		return false
	}
	if e.ExcerptHash != nil && !lowerHex64(*e.ExcerptHash) {
		return false
	}
	for _, id := range e.TranscriptSegmentIDs {
		if !StableID(id) {
			return false
		}
	}
	if e.StartSeconds != nil && e.EndSeconds != nil && *e.EndSeconds < *e.StartSeconds {
		return false
	}
	switch e.Scope {
	case "device_local":
		return e.DeviceID != nil && *e.DeviceID != ""
	case "canonical":
		return e.DeviceID == nil && e.Kind != "local_screen"
	default:
		return false
	}
}

func lowerHex64(s string) bool {
	if len(s) != 64 {
		return false
	}
	for _, r := range s {
		if (r < '0' || r > '9') && (r < 'a' || r > 'f') {
			return false
		}
	}
	return true
}

// Stored returns the entry as a create or update writes it: unset fields are left out.
func (e Evidence) Stored() map[string]any {
	out := map[string]any{"kind": e.Kind, "id": e.ID, "scope": e.Scope}
	putText(out, "version", e.Version)
	putText(out, "device_id", e.DeviceID)
	putText(out, "excerpt_hash", e.ExcerptHash)
	if e.HasSegments {
		ids := make([]any, 0, len(e.TranscriptSegmentIDs))
		for _, id := range e.TranscriptSegmentIDs {
			ids = append(ids, id)
		}
		out["transcript_segment_ids"] = ids
	}
	if e.StartSeconds != nil {
		out["start_seconds"] = *e.StartSeconds
	}
	if e.EndSeconds != nil {
		out["end_seconds"] = *e.EndSeconds
	}
	return out
}

func putText(m map[string]any, name string, s *string) {
	if s != nil {
		m[name] = *s
	}
}

// reader pulls typed values out of a decoded JSON object or stored map and remembers
// whether any had the wrong type.
type reader struct {
	raw map[string]any
	err error
	bad bool
}

func (r *reader) required(name string) string {
	s, ok := r.raw[name].(string)
	if !ok {
		r.bad = true
	}
	return s
}

func (r *reader) optional(name string) *string {
	if r.raw[name] == nil {
		return nil
	}
	s := r.required(name)
	return &s
}

func (r *reader) instant(name string) *time.Time {
	switch v := r.raw[name].(type) {
	case nil:
		return nil
	case time.Time:
		return &v
	case string:
		if t, ok := ParseAwareInstant(v); ok {
			return &t
		}
	}
	r.bad = true
	return nil
}

func (r *reader) seconds(name string) *float64 {
	var n float64
	switch v := r.raw[name].(type) {
	case nil:
		return nil
	case float64:
		n = v
	case int64:
		n = float64(v)
	default:
		r.bad = true
		return nil
	}
	if n < 0 || math.IsNaN(n) || math.IsInf(n, 0) {
		r.bad = true
		return nil
	}
	return &n
}

func (r *reader) ids(name string) ([]string, bool) {
	switch rows := r.raw[name].(type) {
	case nil:
		return nil, false
	case []any:
		out := make([]string, 0, len(rows))
		for _, row := range rows {
			s, ok := row.(string)
			if !ok {
				r.bad = true
			}
			out = append(out, s)
		}
		return out, true
	}
	r.bad = true
	return nil, false
}

// only marks the value bad when it carries a key outside the contract (extra="forbid").
func (r *reader) only(allowed ...string) {
	for name := range r.raw {
		if !slices.Contains(allowed, name) {
			r.bad = true
		}
	}
}

// ParseAwareInstant parses an instant that must carry an explicit offset or Z. The result
// keeps the instant and is expressed in UTC.
func ParseAwareInstant(s string) (time.Time, bool) {
	for _, layout := range []string{
		"2006-01-02T15:04:05.999999999Z07:00", "2006-01-02 15:04:05.999999999Z07:00",
		"2006-01-02T15:04Z07:00", "2006-01-02 15:04Z07:00",
	} {
		if t, err := time.Parse(layout, s); err == nil {
			return t.UTC(), true
		}
	}
	return time.Time{}, false
}

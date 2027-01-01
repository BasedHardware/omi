// Package rules holds the decisions of the action-items unit as functions of values. Nothing
// here reads a clock, a database or the network: the handlers gather the facts, call a rule,
// and the adapter performs what it decided.
package rules

import (
	"maps"
	"strings"
	"time"
)

// Fields is one stored action-item document, users/{uid}/action_items/{id}. Its values are
// the types the document store yields: string, bool, int64, float64, time.Time, []any,
// map[string]any or nil. A key that is absent and a key that holds nil are different
// documents, which is why this is a map and not a struct: old rows omit fields that newer
// rows carry, and the read rules depend on the difference.
type Fields map[string]any

// Stored field names. They are the Python documents' names exactly; both runtimes read the
// same collection.
const (
	FieldDescription        = "description"
	FieldStatus             = "status"
	FieldCompleted          = "completed"
	FieldDeleted            = "deleted"
	FieldGoalID             = "goal_id"
	FieldWorkstreamID       = "workstream_id"
	FieldOwner              = "owner"
	FieldDue                = "due"
	FieldDueAt              = "due_at"
	FieldDueConfidence      = "due_confidence"
	FieldSource             = "source"
	FieldProvenance         = "provenance"
	FieldPriority           = "priority"
	FieldSortOrder          = "sort_order"
	FieldIndentLevel        = "indent_level"
	FieldRecurrenceRule     = "recurrence_rule"
	FieldRecurrenceParentID = "recurrence_parent_id"
	FieldCreatedAt          = "created_at"
	FieldUpdatedAt          = "updated_at"
	FieldCompletedAt        = "completed_at"
	FieldSupersededBy       = "superseded_by"
	FieldConversationID     = "conversation_id"
	FieldIsLocked           = "is_locked"
	FieldExported           = "exported"
	FieldExportDate         = "export_date"
	FieldExportPlatform     = "export_platform"
	FieldAppleReminderID    = "apple_reminder_id"
	FieldSyncRequested      = "sync_requested"
	FieldIdempotencyKey     = "idempotency_key"
	FieldAccountGeneration  = "account_generation"
	FieldSharedFrom         = "shared_from"
	FieldTaskID             = "task_id"
	FieldReminderOrigin     = "reminder_origin"
	FieldCreationReceipt    = "creation_receipt"
)

// Status values of a task. The set is closed.
const (
	StatusActive     = "active"
	StatusCompleted  = "completed"
	StatusCancelled  = "cancelled"
	StatusSuperseded = "superseded"
)

// Defaults a row gets on read and on create when the field is absent.
const (
	DefaultOwner  = "unknown"
	DefaultSource = "legacy"
)

// ListProjection is the field set a list read selects. It leaves out provenance, whose
// evidence arrays dominate the payload of a large account; a listed item reports an empty
// provenance. Order is Python's.
func ListProjection() []string {
	return []string{
		FieldDescription, FieldStatus, FieldCompleted, FieldDeleted, FieldGoalID, FieldWorkstreamID,
		FieldOwner, FieldDueAt, FieldDueConfidence, FieldSource, FieldPriority, FieldSortOrder,
		FieldIndentLevel, FieldRecurrenceRule, FieldRecurrenceParentID, FieldCreatedAt, FieldUpdatedAt,
		FieldCompletedAt, FieldSupersededBy, FieldConversationID, FieldIsLocked, FieldExported,
		FieldExportDate, FieldExportPlatform, FieldAppleReminderID, FieldSyncRequested,
		"pre_pairing_quarantined", "home_hidden_reason", "hidden", "suppressed",
	}
}

// HiddenReadFields is what Hidden reads, for queries that name their fields.
func HiddenReadFields() []string {
	return []string{"pre_pairing_quarantined", "home_hidden_reason", "hidden", "suppressed"}
}

// timestampFields are the four fields the read and write rules coerce to UTC instants.
func timestampFields() []string {
	return []string{FieldCreatedAt, FieldUpdatedAt, FieldDueAt, FieldCompletedAt}
}

// Truthy reports whether a stored value counts as true where Python tests it with `if`:
// nil, false, zero, the empty string and empty containers are false.
func Truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case int64:
		return x != 0
	case float64:
		return x != 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	default:
		return true
	}
}

// Deleted reports whether the row is soft-deleted.
func (f Fields) Deleted() bool { return Truthy(f[FieldDeleted]) }

// Hidden reports whether the row is withheld from product reads. With Deleted it is
// _is_hidden_action_item (backend/database/action_items.py:204-210): a flag counts
// only when it is exactly the boolean true.
func (f Fields) Hidden() bool {
	return f["pre_pairing_quarantined"] == true || f["home_hidden_reason"] == "pre_account_untrusted_capture" ||
		f["hidden"] == true || f["suppressed"] == true
}

// Locked reports whether the row needs a paid plan.
func (f Fields) Locked() bool { return Truthy(f[FieldIsLocked]) }

// Text returns a string field, or "" when it is absent or not a string.
func (f Fields) Text(name string) string {
	s, ok := f[name].(string)
	if !ok {
		return ""
	}
	return s
}

// Instant returns a timestamp field, or false when it is absent or not a timestamp.
func (f Fields) Instant(name string) (time.Time, bool) {
	t, ok := f[name].(time.Time)
	return t, ok
}

// Normalize prepares a stored row for reading. It returns a copy and leaves f untouched.
//
//   - A null completed is treated as absent, so a strict client never sees null.
//   - An absent status is derived from completed; an absent completed from status.
//   - owner, source, provenance, sort_order and indent_level get their defaults when absent.
//   - Each timestamp becomes a UTC instant at microsecond precision. A string timestamp
//     (old and externally written rows) is parsed; one that does not parse is dropped.
func Normalize(f Fields) Fields {
	out := maps.Clone(f)
	if out == nil {
		out = Fields{}
	}
	if v, present := out[FieldCompleted]; present && v == nil {
		delete(out, FieldCompleted)
	}
	if _, present := out[FieldStatus]; !present {
		out[FieldStatus] = statusFor(Truthy(out[FieldCompleted]))
	}
	if _, present := out[FieldCompleted]; !present {
		out[FieldCompleted] = out[FieldStatus] == StatusCompleted
	}
	setDefault(out, FieldOwner, DefaultOwner)
	setDefault(out, FieldSource, DefaultSource)
	setDefault(out, FieldProvenance, []any{})
	setDefault(out, FieldSortOrder, int64(0))
	setDefault(out, FieldIndentLevel, int64(0))
	for _, name := range timestampFields() {
		normalizeInstant(out, name)
	}
	return out
}

func statusFor(completed bool) string {
	if completed {
		return StatusCompleted
	}
	return StatusActive
}

func setDefault(f Fields, name string, value any) {
	if _, present := f[name]; !present {
		f[name] = value
	}
}

func normalizeInstant(f Fields, name string) {
	switch v := f[name].(type) {
	case time.Time:
		f[name] = v.UTC().Round(time.Microsecond)
	case string:
		if v == "" {
			return
		}
		parsed, ok := ParseInstant(v)
		if !ok {
			delete(f, name)
			return
		}
		f[name] = parsed
	}
}

// ParseInstant parses an ISO-8601 instant the way Python's datetime.fromisoformat does for
// the forms the backend has stored: a trailing Z or an explicit offset, a T or a space
// between date and time, optional fractional seconds, or a bare date. A value with no offset
// is taken as UTC. The result is in UTC.
func ParseInstant(s string) (time.Time, bool) {
	text := strings.Replace(s, "Z", "+00:00", 1)
	layouts := []string{
		"2006-01-02T15:04:05.999999999Z07:00", "2006-01-02 15:04:05.999999999Z07:00",
		"2006-01-02T15:04Z07:00", "2006-01-02 15:04Z07:00",
		"2006-01-02T15:04:05.999999999", "2006-01-02 15:04:05.999999999",
		"2006-01-02T15:04", "2006-01-02 15:04", "2006-01-02",
	}
	for _, layout := range layouts {
		if t, err := time.Parse(layout, text); err == nil {
			return t.UTC(), true
		}
	}
	return time.Time{}, false
}

// OtherSources lists the conversation evidence retained privately on cached pages.
func OtherSources(f Fields) []string {
	var ids []string
	if raw := f["source_conversation_id"]; raw != nil {
		id, ok := raw.(string)
		if !ok {
			id = ""
		}
		ids = append(ids, id)
	}
	for _, name := range []string{FieldProvenance, "evidence_refs"} {
		refs, ok := f[name].([]any)
		if !ok {
			continue
		}
		for _, raw := range refs {
			ref, ok := raw.(map[string]any)
			if !ok {
				continue
			}
			if id, ok := ref["id"].(string); ok && ref["kind"] == "conversation" {
				ids = append(ids, id)
			}
		}
	}
	return ids
}

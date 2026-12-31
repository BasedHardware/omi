package rules

import (
	"maps"
	"time"
)

// Draft is a validated create request. The request rules have already reconciled status
// with completed and due with due_at, so a Draft is internally consistent.
type Draft struct {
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
	ConversationID     *string
	IsLocked           bool
	Exported           bool
	ExportDate         *time.Time
	ExportPlatform     *string
	AppleReminderID    *string
}

// Stamp is what the store adds to a new row: one clock reading, the caller's retry key and
// the account generation read in the create transaction.
type Stamp struct {
	Now               time.Time
	IdempotencyKey    string
	AccountGeneration int64
}

// CreateFields is the document a create writes. Unset optional fields are left out, never
// written as null, with one exception Python has too: a due value that is not an instant
// writes due_at as null.
func CreateFields(d Draft, s Stamp) Fields {
	now := s.Now.UTC().Truncate(time.Microsecond)
	f := Fields{
		FieldDescription: d.Description, FieldStatus: d.Status, FieldCompleted: d.Completed,
		FieldOwner: d.Owner, FieldSource: d.Source, FieldProvenance: storedProvenance(d.Provenance),
		FieldSortOrder: d.SortOrder, FieldIndentLevel: d.IndentLevel, FieldIsLocked: d.IsLocked,
		FieldExported: d.Exported, FieldCreatedAt: now, FieldUpdatedAt: now,
		FieldAccountGeneration: s.AccountGeneration,
	}
	putOptional(f, FieldGoalID, d.GoalID)
	putOptional(f, FieldWorkstreamID, d.WorkstreamID)
	putOptional(f, FieldPriority, d.Priority)
	putOptional(f, FieldRecurrenceRule, d.RecurrenceRule)
	putOptional(f, FieldRecurrenceParentID, d.RecurrenceParentID)
	putOptional(f, FieldConversationID, d.ConversationID)
	putOptional(f, FieldExportPlatform, d.ExportPlatform)
	putOptional(f, FieldAppleReminderID, d.AppleReminderID)
	if d.DueConfidence != nil {
		f[FieldDueConfidence] = *d.DueConfidence
	}
	if d.ExportDate != nil {
		f[FieldExportDate] = *d.ExportDate
	}
	if d.DueAt != nil {
		f[FieldDueAt] = d.DueAt.UTC()
	}
	if d.Due != nil {
		f[FieldDue] = d.Due.Stored()
		f[FieldDueAt] = dueInstant(*d.Due)
	}
	if d.Completed {
		f[FieldCompletedAt] = now
	}
	if s.IdempotencyKey != "" {
		f[FieldIdempotencyKey] = s.IdempotencyKey
	}
	return f
}

func dueInstant(d Due) any {
	if d.Kind == "instant" && d.Instant != nil {
		return d.Instant.UTC()
	}
	return nil
}

func putOptional(f Fields, name string, s *string) {
	if s != nil {
		f[name] = *s
	}
}

func storedProvenance(refs []Evidence) []any {
	out := make([]any, 0, len(refs))
	for _, ref := range refs {
		out = append(out, ref.Stored())
	}
	return out
}

// SharedCopy is one task a recipient accepts from a share link.
type SharedCopy struct {
	Description    string
	DueAt          *time.Time
	Token          string
	SenderUID      string
	SenderName     string
	OriginalTaskID string
}

// SharedCopyFields is the document an accepted share writes into the recipient's list: an
// open copy with the sharer recorded, and none of the sharer's other fields.
func SharedCopyFields(c SharedCopy, s Stamp) Fields {
	now := s.Now.UTC().Truncate(time.Microsecond)
	return Fields{
		FieldDescription: c.Description, FieldCompleted: false, FieldStatus: StatusActive,
		FieldDueAt: nullableInstant(c.DueAt), FieldOwner: DefaultOwner, FieldSource: DefaultSource,
		FieldProvenance: []any{}, FieldSortOrder: int64(0), FieldIndentLevel: int64(0),
		FieldCreatedAt: now, FieldUpdatedAt: now, FieldAccountGeneration: s.AccountGeneration,
		FieldSharedFrom: map[string]any{
			"token": c.Token, "sender_uid": c.SenderUID, "sender_name": c.SenderName,
			"original_task_id": c.OriginalTaskID,
		},
	}
}

// PreparePatch normalizes the fields of a partial write before they meet the stored row.
// It returns a copy.
//
//   - Setting due_at without due clears due, so the two can never disagree.
//   - A due value decides due_at: its instant, or null for any other kind.
//   - When either of status and completed is present, the other is derived from it.
//   - Timestamps are expressed in UTC.
func PreparePatch(patch Fields) Fields {
	out := maps.Clone(patch)
	if out == nil {
		out = Fields{}
	}
	_, hasDueAt := out[FieldDueAt]
	if _, hasDue := out[FieldDue]; hasDueAt && !hasDue {
		out[FieldDue] = nil
	}
	if raw, ok := out[FieldDue].(map[string]any); ok {
		if due, err := ParseDue(raw); err == nil {
			out[FieldDue] = due.Stored()
			out[FieldDueAt] = dueInstant(due)
		}
	}
	reconcileLifecycle(out)
	for _, name := range timestampFields() {
		if t, ok := out[name].(time.Time); ok {
			out[name] = t.UTC()
		}
	}
	return out
}

func reconcileLifecycle(f Fields) {
	_, hasStatus := f[FieldStatus]
	_, hasCompleted := f[FieldCompleted]
	if !hasStatus && !hasCompleted {
		return
	}
	if f[FieldStatus] == nil {
		f[FieldStatus] = statusFor(f[FieldCompleted] == true)
	}
	if f[FieldCompleted] == nil {
		f[FieldCompleted] = f[FieldStatus] == StatusCompleted
	}
}

// Write is what an update decided.
type Write struct {
	// Fields are the fields to set, including updated_at. Empty when Changed is false.
	Fields Fields
	// Changed is false when the patch would leave every field as it is; nothing is written.
	Changed bool
	// After is the row as it reads once the write has committed.
	After Fields
}

// Update decides what a prepared patch writes onto the current row.
//
//   - Marking a row exported clears its pending sync request.
//   - Completing a row that is already completed keeps its first completion time.
//   - A patch that changes nothing writes nothing and does not move updated_at.
func Update(current, patch Fields, now time.Time) Write {
	fields := maps.Clone(patch)
	if fields == nil {
		fields = Fields{}
	}
	if fields[FieldExported] == true {
		fields[FieldSyncRequested] = false
	}
	keptCompletion := fields[FieldCompleted] == true && current[FieldCompleted] == true
	if keptCompletion {
		fields[FieldCompletedAt] = current[FieldCompletedAt]
	}
	if unchanged(current, fields, keptCompletion) {
		return Write{After: maps.Clone(current)}
	}
	fields[FieldUpdatedAt] = now.UTC().Truncate(time.Microsecond)
	after := maps.Clone(current)
	maps.Copy(after, fields)
	return Write{Fields: fields, Changed: true, After: after}
}

// unchanged reports whether every patched field already holds the patched value. Only
// scalar values can match; a timestamp matches only when it is the completion time just
// copied from the row; a structured value always counts as a change.
func unchanged(current, patch Fields, keptCompletion bool) bool {
	if _, touches := patch[FieldUpdatedAt]; touches {
		return false
	}
	for name, value := range patch {
		existing, present := current[name]
		if !present {
			return false
		}
		if name == FieldCompletedAt && keptCompletion {
			continue
		}
		if !sameScalar(existing, value) {
			return false
		}
	}
	return true
}

func sameScalar(a, b any) bool {
	switch x := b.(type) {
	case nil:
		return a == nil
	case bool:
		y, ok := a.(bool)
		return ok && x == y
	case int64:
		y, ok := a.(int64)
		return ok && x == y
	case float64:
		y, ok := a.(float64)
		return ok && x == y
	case string:
		y, ok := a.(string)
		return ok && x == y
	default:
		return false
	}
}

// CompletionPatch is the patch of the completion toggle: completed, its status and the
// completion time (now when completing, null when reopening).
func CompletionPatch(completed bool, now time.Time) Fields {
	patch := Fields{FieldCompleted: completed, FieldCompletedAt: nil}
	if completed {
		patch[FieldCompletedAt] = now.UTC().Truncate(time.Microsecond)
	}
	return PreparePatch(patch)
}

// Reorder is one entry of a batch reorder.
type Reorder struct {
	ID          string
	SortOrder   *int64
	IndentLevel *int64
}

// ReorderFields is what a reorder entry writes, or false when it names neither field and
// is therefore a no-op.
func ReorderFields(r Reorder, now time.Time) (Fields, bool) {
	if r.SortOrder == nil && r.IndentLevel == nil {
		return nil, false
	}
	f := Fields{FieldUpdatedAt: now.UTC().Truncate(time.Microsecond)}
	if r.SortOrder != nil {
		f[FieldSortOrder] = *r.SortOrder
	}
	if r.IndentLevel != nil {
		f[FieldIndentLevel] = *r.IndentLevel
	}
	return f, true
}

// SyncEntry is one entry of a reminders sync batch. A nil pointer means the client did not
// send the field; DueAtSet distinguishes "clear the due date" from "leave it".
type SyncEntry struct {
	ID              string
	Description     *string
	Completed       *bool
	DueAt           *time.Time
	DueAtSet        bool
	Exported        *bool
	ExportPlatform  *string
	AppleReminderID *string
}

// SyncPatch is the patch a sync entry asks for, before it meets the stored row. It is empty
// when the entry names no field.
func SyncPatch(e SyncEntry, now time.Time) Fields {
	patch := Fields{}
	if e.Description != nil {
		patch[FieldDescription] = *e.Description
	}
	if e.Completed != nil {
		patch[FieldCompleted] = *e.Completed
		patch[FieldCompletedAt] = nil
		if *e.Completed {
			patch[FieldCompletedAt] = now.UTC().Truncate(time.Microsecond)
		}
	}
	if e.DueAtSet {
		patch[FieldDueAt] = nullableInstant(e.DueAt)
	}
	if e.Exported != nil {
		patch[FieldExported] = *e.Exported
	}
	putOptional(patch, FieldExportPlatform, e.ExportPlatform)
	putOptional(patch, FieldAppleReminderID, e.AppleReminderID)
	if len(patch) == 0 {
		return patch
	}
	return PreparePatch(patch)
}

// SyncWrite decides what a sync entry writes onto the current row. Unlike Update it always
// writes and always moves updated_at: the sync route has no no-op detection.
func SyncWrite(current, patch Fields, now time.Time) Write {
	fields := maps.Clone(patch)
	fields[FieldUpdatedAt] = now.UTC().Truncate(time.Microsecond)
	if fields[FieldExported] == true {
		fields[FieldSyncRequested] = false
	}
	if fields[FieldCompleted] == true && current[FieldCompleted] == true {
		fields[FieldCompletedAt] = current[FieldCompletedAt]
	}
	after := maps.Clone(current)
	maps.Copy(after, fields)
	return Write{Fields: fields, Changed: true, After: after}
}

// MirrorCompletion edits the transaction's private conversation snapshot in place.
// A linked row follows only its task. Legacy copies follow the exact wording.
// It returns the updated array, or nil when no write is needed.
func MirrorCompletion(conversation Fields, id, description string, done bool, now time.Time) []any {
	if conversation.Deleted() || conversation.Hidden() || Truthy(conversation["recording"]) {
		return nil
	}
	structured, ok := conversation["structured"].(map[string]any)
	if !ok {
		return nil
	}
	rows, ok := structured["action_items"].([]any)
	if !ok {
		return nil
	}
	var changed []any
	for _, value := range rows {
		row, ok := value.(map[string]any)
		if !ok || Truthy(row[FieldCompleted]) == done {
			continue
		}
		same := row[FieldDescription] == description
		if linked := row["target_task_id"]; Truthy(linked) {
			same = linked == id
		}
		if !same {
			continue
		}
		row[FieldCompleted] = done
		row[FieldCompletedAt] = nil
		if done {
			row[FieldCompletedAt] = now.UTC()
		}
		changed = rows
	}
	return changed
}

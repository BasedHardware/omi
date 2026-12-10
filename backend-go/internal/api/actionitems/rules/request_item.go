package rules

import (
	"strings"
	"time"
)

// ParseCreate validates the body of a create request. Unknown fields are ignored: released
// clients send historical ones. On success the Draft is internally consistent.
func ParseCreate(data []byte, loc ...string) (Draft, []Violation) {
	b, errs := decodeObject(data, loc...)
	if errs != nil {
		return Draft{}, errs
	}
	return draftFrom(b)
}

func draftFrom(b *body) (Draft, []Violation) {
	d := Draft{Owner: "user", Source: "manual"}
	if !b.has(FieldDescription) {
		b.fail(FieldDescription, TypeMissing)
	} else {
		d.Description = b.text(FieldDescription, 1, 4096)
	}
	status := b.optionalEnum(FieldStatus, statuses()...)
	completed := b.optionalFlag(FieldCompleted)
	d.GoalID = b.optionalID(FieldGoalID)
	d.WorkstreamID = b.optionalID(FieldWorkstreamID)
	if b.has(FieldOwner) {
		d.Owner = b.enum(FieldOwner, "user", "other", "unknown")
	}
	d.Due = b.optionalDue(FieldDue)
	d.DueAt = b.optionalAware(FieldDueAt)
	d.DueConfidence = b.optionalUnit(FieldDueConfidence)
	if b.has(FieldSource) {
		d.Source = b.text(FieldSource, 1, 64)
	}
	d.Provenance, _ = b.evidence(FieldProvenance)
	d.Priority = b.optionalEnum(FieldPriority, "high", "medium", "low")
	draftLayout(b, &d)
	d.ExportDate = b.optionalAware(FieldExportDate)
	d.ExportPlatform = b.optionalText(FieldExportPlatform, 0, 64)
	d.AppleReminderID = b.optionalText(FieldAppleReminderID, 0, 512)
	if len(b.errs) > 0 {
		return Draft{}, b.errs
	}
	return finishDraft(b, d, status, completed)
}

// draftLayout reads the fields that have a non-null default.
func draftLayout(b *body, d *Draft) {
	if b.has(FieldSortOrder) {
		d.SortOrder = b.integer(FieldSortOrder, minInt, maxInt)
	}
	if b.has(FieldIndentLevel) {
		d.IndentLevel = b.integer(FieldIndentLevel, 0, 3)
	}
	d.RecurrenceRule = b.optionalText(FieldRecurrenceRule, 0, 128)
	d.RecurrenceParentID = b.optionalID(FieldRecurrenceParentID)
	d.ConversationID = b.optionalID(FieldConversationID)
	if b.has(FieldIsLocked) {
		d.IsLocked = b.flag(FieldIsLocked)
	}
	if b.has(FieldExported) {
		d.Exported = b.flag(FieldExported)
	}
}

const (
	minInt = -1 << 63
	maxInt = 1<<63 - 1
)

// finishDraft applies the two whole-request rules: due and due_at agree, and completed
// agrees with status. A missing status is derived from completed.
func finishDraft(b *body, d Draft, status *string, completed *bool) (Draft, []Violation) {
	dueAt, ok := reconcileDue(d.Due, d.DueAt)
	if !ok {
		return Draft{}, []Violation{{Loc: b.loc, Type: TypeValue}}
	}
	d.DueAt = dueAt
	d.Status = StatusActive
	switch {
	case status != nil:
		d.Status = *status
	case completed != nil && *completed:
		d.Status = StatusCompleted
	}
	d.Completed = d.Status == StatusCompleted
	if completed != nil && *completed != d.Completed {
		return Draft{}, []Violation{{Loc: b.loc, Type: TypeValue}}
	}
	return d, nil
}

// ParseCreateBatch validates the body of a batch create: a JSON array of create requests.
func ParseCreateBatch(data []byte, loc ...string) ([]Draft, []Violation) {
	rows, errs := decodeArray(data, loc...)
	if errs != nil {
		return nil, errs
	}
	drafts := make([]Draft, 0, len(rows))
	var all []Violation
	for i, row := range rows {
		itemLoc := append(append([]string{}, loc...), itoa(i))
		raw, ok := row.(map[string]any)
		if !ok {
			all = append(all, Violation{Loc: itemLoc, Type: TypeObject})
			continue
		}
		draft, itemErrs := draftFrom(&body{raw: raw, loc: itemLoc})
		all = append(all, itemErrs...)
		drafts = append(drafts, draft)
	}
	if len(all) > 0 {
		return nil, all
	}
	return drafts, nil
}

// Change is a validated update request.
type Change struct {
	// Patch holds exactly the fields the client set (plus the derived status or completed),
	// in stored form. A null value clears the field.
	Patch Fields
	// Completes is true when the request marks the task completed.
	Completes bool
	// Lifecycle is true when the request names completed or status at all.
	Lifecycle bool
}

// nonNullable are the update fields a client may omit but may not send as null.
func nonNullable() []string {
	return []string{
		FieldDescription, FieldStatus, FieldCompleted, FieldOwner, FieldSource, FieldProvenance,
		FieldSortOrder, FieldIndentLevel, FieldExported,
	}
}

// updatable are the fields an update request may set, in contract order.
func updatable() []string {
	return []string{
		FieldDescription, FieldStatus, FieldCompleted, FieldGoalID, FieldWorkstreamID, FieldOwner,
		FieldDue, FieldDueAt, FieldDueConfidence, FieldSource, FieldProvenance, FieldPriority,
		FieldSortOrder, FieldIndentLevel, FieldRecurrenceRule, FieldRecurrenceParentID,
		FieldSupersededBy, FieldExported, FieldExportDate, FieldExportPlatform, FieldAppleReminderID,
	}
}

const fieldClearDueAt = "clear_due_at"

// ParseUpdate validates the body of an update request. Unknown fields are ignored.
//
//   - At least one known field must be present.
//   - description, status, completed, owner, source, provenance, sort_order, indent_level
//     and exported may be omitted but not null.
//   - A description is trimmed and may not be blank.
//   - status and completed must agree; either one derives the other.
//   - clear_due_at: true clears the due time.
func ParseUpdate(data []byte, loc ...string) (Change, []Violation) {
	b, errs := decodeObject(data, loc...)
	if errs != nil {
		return Change{}, errs
	}
	patch := Fields{}
	due, dueAt := readUpdate(b, patch)
	clear := b.has(fieldClearDueAt) && b.flag(fieldClearDueAt)
	if len(b.errs) > 0 {
		return Change{}, b.errs
	}
	invalid := []Violation{{Loc: b.loc, Type: TypeValue}}
	if len(patch) == 0 && !b.has(fieldClearDueAt) {
		return Change{}, invalid
	}
	for _, name := range nonNullable() {
		if value, present := patch[name]; present && value == nil {
			return Change{}, invalid
		}
	}
	if !finishUpdate(patch, due, dueAt) {
		return Change{}, invalid
	}
	if clear {
		patch[FieldDueAt] = nil
	}
	_, hasCompleted := patch[FieldCompleted]
	return Change{Patch: patch, Completes: patch[FieldCompleted] == true, Lifecycle: hasCompleted}, nil
}

// readUpdate reads every updatable field the client sent into patch, in stored form.
func readUpdate(b *body, patch Fields) (*Due, *time.Time) {
	var due *Due
	var dueAt *time.Time
	for _, name := range updatable() {
		if !b.has(name) {
			continue
		}
		if b.null(name) {
			patch[name] = nil
			continue
		}
		switch name {
		case FieldDue:
			if due = b.optionalDue(name); due != nil {
				patch[name] = due.Stored()
			}
		case FieldDueAt:
			if dueAt = b.optionalAware(name); dueAt != nil {
				patch[name] = *dueAt
			}
		default:
			patch[name] = readUpdateField(b, name)
		}
	}
	return due, dueAt
}

func readUpdateField(b *body, name string) any {
	switch name {
	case FieldDescription:
		return b.text(name, 1, 4096)
	case FieldStatus:
		return b.enum(name, statuses()...)
	case FieldOwner:
		return b.enum(name, "user", "other", "unknown")
	case FieldPriority:
		return b.enum(name, "high", "medium", "low")
	case FieldCompleted, FieldExported:
		return b.flag(name)
	case FieldGoalID, FieldWorkstreamID, FieldRecurrenceParentID, FieldSupersededBy:
		return deref(b.optionalID(name))
	case FieldDueConfidence:
		return *b.optionalUnit(name)
	case FieldSource:
		return b.text(name, 1, 64)
	case FieldProvenance:
		refs, _ := b.evidence(name)
		return storedProvenance(refs)
	case FieldSortOrder:
		return b.integer(name, minInt, maxInt)
	case FieldIndentLevel:
		return b.integer(name, 0, 3)
	case FieldRecurrenceRule:
		return b.text(name, 0, 128)
	case FieldExportDate:
		return nullableInstant(b.optionalAware(name))
	case FieldExportPlatform:
		return b.text(name, 0, 64)
	default:
		return b.text(name, 0, 512)
	}
}

func deref(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}

// finishUpdate applies the whole-request rules of an update to the patch and reports
// whether they hold.
func finishUpdate(patch Fields, due *Due, dueAt *time.Time) bool {
	resolved, ok := reconcileDue(due, dueAt)
	if !ok {
		return false
	}
	if due != nil && due.Kind == "instant" {
		patch[FieldDueAt] = *resolved
	}
	if description, present := patch[FieldDescription].(string); present {
		trimmed := strings.TrimSpace(description)
		if trimmed == "" {
			return false
		}
		patch[FieldDescription] = trimmed
	}
	status, hasStatus := patch[FieldStatus].(string)
	completed, hasCompleted := patch[FieldCompleted].(bool)
	switch {
	case hasStatus && hasCompleted:
		return completed == (status == StatusCompleted)
	case hasStatus:
		patch[FieldCompleted] = status == StatusCompleted
	case hasCompleted:
		patch[FieldStatus] = statusFor(completed)
	}
	return true
}

// UpdatePatch turns a validated update into the prepared patch the store applies: it stamps
// the completion time when the request completes the task, clears it when the request
// names the lifecycle without completing, and normalizes the rest.
func UpdatePatch(c Change, now time.Time) Fields {
	patch := PreparePatch(c.Patch)
	switch {
	case c.Completes:
		patch[FieldCompletedAt] = now.UTC().Truncate(time.Microsecond)
	case c.Lifecycle:
		patch[FieldCompletedAt] = nil
	}
	return patch
}

// LinksOf returns the goal and workstream a write would leave the task linked to, and
// whether the write touches either link.
func LinksOf(current, patch Fields) (goalID, workstreamID *string, touched bool) {
	_, setsGoal := patch[FieldGoalID]
	_, setsWorkstream := patch[FieldWorkstreamID]
	pick := func(name string, set bool) *string {
		source := current
		if set {
			source = patch
		}
		if s, ok := source[name].(string); ok {
			return &s
		}
		return nil
	}
	return pick(FieldGoalID, setsGoal), pick(FieldWorkstreamID, setsWorkstream), setsGoal || setsWorkstream
}

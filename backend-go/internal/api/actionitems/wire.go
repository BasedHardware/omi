package actionitems

import (
	"math"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

// stamp is an instant on the wire, as the Python response model writes it: UTC with a Z
// suffix, and six fractional digits only when the microseconds are not zero.
type stamp time.Time

// MarshalJSON writes the instant in the response contract's form.
func (s stamp) MarshalJSON() ([]byte, error) {
	t := time.Time(s).UTC()
	layout := `"2006-01-02T15:04:05Z"`
	if t.Nanosecond()/1000 != 0 {
		layout = `"2006-01-02T15:04:05.000000Z"`
	}
	return []byte(t.Format(layout)), nil
}

func stampOf(t *time.Time) *stamp {
	if t == nil {
		return nil
	}
	s := stamp(*t)
	return &s
}

// number is a float on the wire, written as Python writes one: a whole value keeps its
// ".0", so a body and its entity tag are the same bytes in both runtimes.
type number float64

// MarshalJSON writes the float the way Python's float repr does.
func (n number) MarshalJSON() ([]byte, error) {
	f := float64(n)
	if magnitude := math.Abs(f); f != 0 && (magnitude < 1e-4 || magnitude >= 1e16) {
		return []byte(strconv.FormatFloat(f, 'e', -1, 64)), nil
	}
	text := strconv.FormatFloat(f, 'f', -1, 64)
	if f == math.Trunc(f) {
		text += ".0"
	}
	return []byte(text), nil
}

func numberOf(f *float64) *number {
	if f == nil {
		return nil
	}
	n := number(*f)
	return &n
}

// itemWire is the response form of one action item: every field of the contract, null
// when it has no value.
type itemWire struct {
	ID                 string         `json:"id"`
	TaskID             string         `json:"task_id"`
	ReminderOrigin     map[string]any `json:"reminder_origin"`
	CreationReceipt    map[string]any `json:"creation_receipt"`
	Description        string         `json:"description"`
	Status             string         `json:"status"`
	Completed          bool           `json:"completed"`
	GoalID             *string        `json:"goal_id"`
	WorkstreamID       *string        `json:"workstream_id"`
	Owner              string         `json:"owner"`
	Due                *dueWire       `json:"due"`
	DueAt              *stamp         `json:"due_at"`
	DueConfidence      *number        `json:"due_confidence"`
	Source             string         `json:"source"`
	Provenance         []evidenceWire `json:"provenance"`
	Priority           *string        `json:"priority"`
	SortOrder          int64          `json:"sort_order"`
	IndentLevel        int64          `json:"indent_level"`
	RecurrenceRule     *string        `json:"recurrence_rule"`
	RecurrenceParentID *string        `json:"recurrence_parent_id"`
	CreatedAt          *stamp         `json:"created_at"`
	UpdatedAt          *stamp         `json:"updated_at"`
	CompletedAt        *stamp         `json:"completed_at"`
	SupersededBy       *string        `json:"superseded_by"`
	ConversationID     *string        `json:"conversation_id"`
	IsLocked           bool           `json:"is_locked"`
	Exported           bool           `json:"exported"`
	ExportDate         *stamp         `json:"export_date"`
	ExportPlatform     *string        `json:"export_platform"`
	AppleReminderID    *string        `json:"apple_reminder_id"`
}

type dueWire struct {
	Kind       string  `json:"kind"`
	Date       *string `json:"date"`
	Timezone   *string `json:"timezone"`
	Instant    *stamp  `json:"instant"`
	Expression *string `json:"expression"`
	YearBasis  *string `json:"year_basis"`
	Reason     *string `json:"reason"`
}

type evidenceWire struct {
	Kind                 string   `json:"kind"`
	ID                   string   `json:"id"`
	Version              *string  `json:"version"`
	Scope                string   `json:"scope"`
	DeviceID             *string  `json:"device_id"`
	ExcerptHash          *string  `json:"excerpt_hash"`
	TranscriptSegmentIDs []string `json:"transcript_segment_ids"`
	StartSeconds         *number  `json:"start_seconds"`
	EndSeconds           *number  `json:"end_seconds"`
}

func wireItem(item rules.Item) itemWire {
	out := itemWire{
		ID: item.ID, TaskID: item.TaskID, ReminderOrigin: item.ReminderOrigin, CreationReceipt: item.CreationReceipt,
		Description: item.Description, Status: item.Status, Completed: item.Completed, GoalID: item.GoalID,
		WorkstreamID: item.WorkstreamID, Owner: item.Owner, DueAt: stampOf(item.DueAt),
		DueConfidence: numberOf(item.DueConfidence), Source: item.Source, Priority: item.Priority,
		SortOrder: item.SortOrder, IndentLevel: item.IndentLevel, RecurrenceRule: item.RecurrenceRule,
		RecurrenceParentID: item.RecurrenceParentID, CreatedAt: stampOf(item.CreatedAt),
		UpdatedAt: stampOf(item.UpdatedAt), CompletedAt: stampOf(item.CompletedAt), SupersededBy: item.SupersededBy,
		ConversationID: item.ConversationID, IsLocked: item.IsLocked, Exported: item.Exported,
		ExportDate: stampOf(item.ExportDate), ExportPlatform: item.ExportPlatform, AppleReminderID: item.AppleReminderID,
		Provenance: make([]evidenceWire, 0, len(item.Provenance)),
	}
	if due := item.Due; due != nil {
		out.Due = &dueWire{
			Kind: due.Kind, Date: due.Date, Timezone: due.Timezone, Instant: stampOf(due.Instant),
			Expression: due.Expression, YearBasis: due.YearBasis, Reason: due.Reason,
		}
	}
	for _, ref := range item.Provenance {
		wire := evidenceWire{
			Kind: ref.Kind, ID: ref.ID, Version: ref.Version, Scope: ref.Scope, DeviceID: ref.DeviceID,
			ExcerptHash: ref.ExcerptHash, StartSeconds: numberOf(ref.StartSeconds), EndSeconds: numberOf(ref.EndSeconds),
		}
		if ref.HasSegments {
			wire.TranscriptSegmentIDs = append([]string{}, ref.TranscriptSegmentIDs...)
		}
		out.Provenance = append(out.Provenance, wire)
	}
	return out
}

// wireRow projects one stored row for a single-item response. The row need not be
// normalized. It returns rules.ErrMalformed for a row the contract cannot show.
func wireRow(id string, fields rules.Fields) (itemWire, error) {
	item, err := rules.Project(id, rules.Normalize(fields))
	if err != nil {
		return itemWire{}, err
	}
	return wireItem(item), nil
}

// wireRows projects rows for a list response, leaving out any the contract cannot show, so
// one malformed row never fails a whole list (backend/routers/action_items.py:145-156).
func wireRows(rows []rules.Row, truncateLocked bool) []itemWire {
	out := make([]itemWire, 0, len(rows))
	for _, row := range rows {
		item, err := rules.Project(row.ID, rules.Normalize(row.Fields))
		if err != nil {
			continue
		}
		if truncateLocked {
			item = rules.TruncateLocked(item)
		}
		out = append(out, wireItem(item))
	}
	return out
}

type itemsWire struct {
	ActionItems []itemWire `json:"action_items"`
}

type listWire struct {
	ActionItems []itemWire `json:"action_items"`
	HasMore     bool       `json:"has_more"`
	Truncated   bool       `json:"truncated"`
}

type pendingSyncWire struct {
	PendingExport []itemWire `json:"pending_export"`
	SyncedItems   []itemWire `json:"synced_items"`
}

type idsWire struct {
	IDs            []string `json:"ids"`
	CompletedScope *bool    `json:"completed_scope"`
}

type conversationItemsWire struct {
	ActionItems    []itemWire `json:"action_items"`
	ConversationID string     `json:"conversation_id"`
}

type countsWire struct {
	Total      int64 `json:"total"`
	Completed  int64 `json:"completed"`
	Incomplete int64 `json:"incomplete"`
}

// receiptWire is a batch mutation's answer. The id lists are present only when the batch
// was not a plain success; locked_ids only when some id was locked.
type receiptWire struct {
	Status       string   `json:"status"`
	UpdatedCount int      `json:"updated_count"`
	UpdatedIDs   []string `json:"updated_ids,omitempty"`
	MissingIDs   []string `json:"missing_ids,omitempty"`
	NoopIDs      []string `json:"noop_ids,omitempty"`
	LockedIDs    []string `json:"locked_ids,omitempty"`
}

type receiptDetailWire struct {
	Status       string   `json:"status"`
	UpdatedCount int      `json:"updated_count"`
	UpdatedIDs   []string `json:"updated_ids"`
	MissingIDs   []string `json:"missing_ids"`
	NoopIDs      []string `json:"noop_ids"`
	LockedIDs    []string `json:"locked_ids,omitempty"`
}

func wireReceipt(r rules.Receipt) any {
	if !r.Detailed() {
		return receiptWire{Status: "ok", UpdatedCount: len(r.Updated)}
	}
	list := func(ids []string) []string { return append([]string{}, ids...) }
	return receiptDetailWire{
		Status: "ok", UpdatedCount: len(r.Updated), UpdatedIDs: list(r.Updated), MissingIDs: list(r.Missing),
		NoopIDs: list(r.Noop), LockedIDs: r.SortedLocked(),
	}
}

type deletedWire struct {
	Status       string   `json:"status"`
	DeletedCount int      `json:"deleted_count"`
	DeletedIDs   []string `json:"deleted_ids"`
}

type deletedCountWire struct {
	Status       string `json:"status"`
	DeletedCount int    `json:"deleted_count"`
}

type createdBatchWire struct {
	ActionItems  []itemWire `json:"action_items"`
	CreatedCount int        `json:"created_count"`
}

type shareWire struct {
	URL   string `json:"url"`
	Token string `json:"token"`
}

type sharedTaskWire struct {
	Description string `json:"description"`
	DueAt       *stamp `json:"due_at"`
}

type sharedWire struct {
	SenderName string           `json:"sender_name"`
	Tasks      []sharedTaskWire `json:"tasks"`
	Count      int              `json:"count"`
}

type acceptedWire struct {
	Created []string `json:"created"`
	Count   int      `json:"count"`
}

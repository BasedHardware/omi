package rules

import (
	"bytes"
	"encoding/json"
	"strconv"
	"time"
)

// Batch size limits of the request contracts.
const (
	MaxReorderItems = 500
	MaxSyncItems    = 100
	MaxDeleteIDs    = 10000
	MaxShareTasks   = 20
	MaxCreateBatch  = 400
)

func itoa(i int) string { return strconv.Itoa(i) }

// decodeArray parses a JSON array, keeping numbers exact.
func decodeArray(data []byte, loc ...string) ([]any, []Violation) {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil || decoder.More() {
		return nil, []Violation{{Loc: loc, Type: TypeJSONInvalid}}
	}
	rows, ok := value.([]any)
	if !ok {
		return nil, []Violation{{Loc: loc, Type: TypeList}}
	}
	return rows, nil
}

// list reads a required array field with length bounds and returns its object rows, each
// with the location of its index.
func (b *body) list(name string, minLen, maxLen int) []*body {
	if !b.has(name) {
		b.fail(name, TypeMissing)
		return nil
	}
	rows, ok := b.raw[name].([]any)
	switch {
	case !ok:
		b.fail(name, TypeList)
		return nil
	case len(rows) < minLen:
		b.fail(name, TypeTooFew)
		return nil
	case len(rows) > maxLen:
		b.fail(name, TypeTooMany)
		return nil
	}
	out := make([]*body, 0, len(rows))
	for i, row := range rows {
		loc := append(append([]string{}, b.loc...), name, itoa(i))
		raw, isObject := row.(map[string]any)
		if !isObject {
			b.errs = append(b.errs, Violation{Loc: loc, Type: TypeObject})
			continue
		}
		out = append(out, &body{raw: raw, loc: loc})
	}
	return out
}

// strings reads a required array of strings with length bounds.
func (b *body) strings(name string, minLen, maxLen int) []string {
	if !b.has(name) {
		b.fail(name, TypeMissing)
		return nil
	}
	rows, ok := b.raw[name].([]any)
	switch {
	case !ok:
		b.fail(name, TypeList)
		return nil
	case len(rows) < minLen:
		b.fail(name, TypeTooFew)
		return nil
	case len(rows) > maxLen:
		b.fail(name, TypeTooMany)
		return nil
	}
	out := make([]string, 0, len(rows))
	for i, row := range rows {
		s, isString := row.(string)
		if !isString {
			b.errs = append(b.errs, Violation{Loc: append(append([]string{}, b.loc...), name, itoa(i)), Type: TypeString})
		}
		out = append(out, s)
	}
	return out
}

func (b *body) requiredText(name string) string {
	if !b.has(name) {
		b.fail(name, TypeMissing)
		return ""
	}
	return b.text(name, 0, 0)
}

// collect gathers the violations of a body and of the rows read from it.
func collect(b *body, rows []*body) []Violation {
	errs := b.errs
	for _, row := range rows {
		errs = append(errs, row.errs...)
	}
	return errs
}

// ParseReorder validates the body of a batch reorder: up to 500 entries, each an id with
// an optional sort order and an optional indent level from 0 to 3.
func ParseReorder(data []byte, loc ...string) ([]Reorder, []Violation) {
	b, errs := decodeObject(data, loc...)
	if errs != nil {
		return nil, errs
	}
	rows := b.list("items", 0, MaxReorderItems)
	out := make([]Reorder, 0, len(rows))
	for _, row := range rows {
		out = append(out, Reorder{
			ID:          row.requiredText("id"),
			SortOrder:   row.optionalInteger(FieldSortOrder, minInt, maxInt),
			IndentLevel: row.optionalInteger(FieldIndentLevel, 0, 3),
		})
	}
	if errs := collect(b, rows); len(errs) > 0 {
		return nil, errs
	}
	return out, nil
}

// ParseSync validates the body of a reminders sync batch: up to 100 entries.
func ParseSync(data []byte, loc ...string) ([]SyncEntry, []Violation) {
	b, errs := decodeObject(data, loc...)
	if errs != nil {
		return nil, errs
	}
	rows := b.list("items", 0, MaxSyncItems)
	out := make([]SyncEntry, 0, len(rows))
	for _, row := range rows {
		entry := SyncEntry{
			ID:              row.requiredText("id"),
			Description:     row.optionalText(FieldDescription, 0, 0),
			Completed:       row.optionalFlag(FieldCompleted),
			DueAtSet:        row.has(FieldDueAt),
			Exported:        row.optionalFlag(FieldExported),
			ExportPlatform:  row.optionalText(FieldExportPlatform, 0, 0),
			AppleReminderID: row.optionalText(FieldAppleReminderID, 0, 0),
		}
		entry.DueAt = row.optionalInstant(FieldDueAt)
		out = append(out, entry)
	}
	if errs := collect(b, rows); len(errs) > 0 {
		return nil, errs
	}
	return out, nil
}

// optionalInstant reads an instant that may omit its offset; a bare value is UTC.
func (b *body) optionalInstant(name string) *time.Time {
	if b.null(name) {
		return nil
	}
	s, ok := b.raw[name].(string)
	if !ok {
		b.fail(name, TypeDatetime)
		return nil
	}
	t, parsed := ParseInstant(s)
	if !parsed {
		b.fail(name, TypeDatetime)
		return nil
	}
	return &t
}

// ParseDeleteIDs validates the body of a batch delete: 1 to 10,000 ids.
func ParseDeleteIDs(data []byte, loc ...string) ([]string, []Violation) {
	return parseStrings(data, "ids", MaxDeleteIDs, loc...)
}

// ParseShare validates the body of a share request: 1 to 20 task ids.
func ParseShare(data []byte, loc ...string) ([]string, []Violation) {
	return parseStrings(data, "task_ids", MaxShareTasks, loc...)
}

func parseStrings(data []byte, name string, maxLen int, loc ...string) ([]string, []Violation) {
	b, errs := decodeObject(data, loc...)
	if errs != nil {
		return nil, errs
	}
	ids := b.strings(name, 1, maxLen)
	if len(b.errs) > 0 {
		return nil, b.errs
	}
	return ids, nil
}

// ParseAccept validates the body of an accept request and returns its share token.
func ParseAccept(data []byte, loc ...string) (string, []Violation) {
	b, errs := decodeObject(data, loc...)
	if errs != nil {
		return "", errs
	}
	token := b.requiredText("token")
	if len(b.errs) > 0 {
		return "", b.errs
	}
	return token, nil
}

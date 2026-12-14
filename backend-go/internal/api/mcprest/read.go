package mcprest

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (d Deps) goals(ctx context.Context, call apix.Call, key KeyRef, in apix.Input) (apix.Output, error) {
	if err := d.touch(ctx, call, key); err != nil {
		return apix.Output{}, err
	}
	q := query{in: in}
	inactive := q.flag("include_inactive")
	if len(q.issues) != 0 {
		return apix.Output{}, q.invalid()
	}
	rows, err := d.Goals.StoredList(ctx, call, inactive != nil && *inactive)
	if err != nil {
		return apix.Output{}, err
	}
	body := make([]any, 0, len(rows))
	for _, row := range rows {
		body = append(body, rules.GoalWire(row))
	}
	return apix.Output{Body: body}, nil
}

func (d Deps) actionItems(ctx context.Context, call apix.Call, key KeyRef, in apix.Input) (apix.Output, error) {
	if err := d.touch(ctx, call, key); err != nil {
		return apix.Output{}, err
	}
	decoder := query{in: in}
	q := decoder.action()
	if len(decoder.issues) != 0 {
		return apix.Output{}, decoder.invalid()
	}
	if q.updatedSince != nil {
		return d.syncPage(ctx, call, q)
	}
	return d.listPage(ctx, call, q)
}

func (d Deps) listPage(ctx context.Context, call apix.Call, q actionQuery) (apix.Output, error) {
	filter := ListQuery{Completed: q.completed, Limit: q.limit + 1, Offset: q.offset}
	var start, end *string
	if q.dueStart != nil {
		instant := q.dueStart.Instant()
		filter.DueStart = &instant
		formatted := q.dueStart.ISOFormat()
		start = &formatted
	}
	if q.dueEnd != nil {
		instant := q.dueEnd.Instant()
		filter.DueEnd = &instant
		formatted := q.dueEnd.ISOFormat()
		end = &formatted
	}
	fp := ListFingerprint(q.completed, start, end)
	if q.cursor != nil {
		if q.offset != 0 {
			return apix.Output{}, badRequest("cursor and offset are mutually exclusive.")
		}
		offset, err := DecodeOffset(*q.cursor, call.Tenant(), fp)
		if err != nil {
			return apix.Output{}, badRequest("Invalid cursor")
		}
		filter.Offset = offset
	}
	// Python caps demand at 2,000 before slicing. Saturate here so the
	// shared reader can add the lookahead without overflowing an int.
	filter.Offset = min(filter.Offset, 2000)
	fetched, err := d.ActionItems.List(ctx, call, filter)
	if err != nil {
		return apix.Output{}, actionReadError(err)
	}
	rows := make([]Document, 0, len(fetched))
	for _, row := range fetched {
		if !rules.Truthy(row["deleted"]) {
			rows = append(rows, row)
		}
	}
	next := ""
	if len(rows) > q.limit {
		rows = rows[:q.limit]
		next = EncodeOffset(call.Tenant(), fp, filter.Offset+len(rows))
	}
	return page(rows, next, false), nil
}

func (d Deps) syncPage(ctx context.Context, call apix.Call, q actionQuery) (apix.Output, error) {
	since, err := parseSince(*q.updatedSince)
	if err != nil {
		return apix.Output{}, err
	}
	if q.completed != nil || q.dueStart != nil || q.dueEnd != nil {
		return apix.Output{}, badRequest("completed/due-date filters are not supported with updated_since.")
	}
	if q.offset != 0 {
		return apix.Output{}, badRequest("offset is not supported with updated_since; use cursor.")
	}
	fp := SyncFingerprint(since.ISOFormat())
	var after *Keyset
	if q.cursor != nil {
		position, invalid := DecodeKeyset(*q.cursor, call.Tenant(), fp)
		if invalid != nil {
			return apix.Output{}, badRequest("Invalid cursor")
		}
		after = &position
	}
	rows, resume, err := d.ActionItems.SyncPage(ctx, call, since.Instant(), after, q.limit)
	if err != nil {
		return apix.Output{}, actionReadError(err)
	}
	next := ""
	if resume != nil {
		next = EncodeKeyset(call.Tenant(), fp, *resume)
	}
	return page(rows, next, true), nil
}

func page(rows []Document, next string, sync bool) apix.Output {
	body := make([]rules.ActionItem, 0, len(rows))
	for _, row := range rows {
		if item, ok := rules.ProjectActionItem(row, sync); ok {
			body = append(body, item)
		}
	}
	out := apix.Output{Body: body}
	if next != "" {
		out.Header = map[string]string{"X-Next-Cursor": next}
	}
	return out
}

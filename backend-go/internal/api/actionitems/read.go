package actionitems

import (
	"context"
	"encoding/json"
	"fmt"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// admit is the access decision of one row as a response: nil, 404 or 402.
func admit(found bool, fields rules.Fields) error {
	access := rules.Admit(found, fields)
	if access == rules.AccessMissing {
		return errItemNotFound()
	}
	if access == rules.AccessLocked {
		return errItemLocked()
	}
	return nil
}

func (u unit) get(ctx context.Context, call apix.Call, id string) (apix.Output, error) {
	fields, found, err := u.p.Reader.Get(ctx, call, id, true)
	if err != nil {
		return apix.Output{}, known(err)
	}
	if refused := admit(found, fields); refused != nil {
		return apix.Output{}, refused
	}
	return itemGetOutput(id, fields), nil
}

func itemGetOutput(id string, fields rules.Fields) apix.Output {
	row, err := wireRow(id, fields)
	if err != nil {
		return apix.Output{
			Status: 500,
			Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
			Stream: func(_ context.Context, w apix.StreamWriter) error {
				_, err := w.Write([]byte("Internal Server Error"))
				return err
			},
		}
	}
	return json200(row)
}

// shown projects one row for a single-item response; a row the contract cannot show is a
// 500, as it is in Python where the response model raises.
func shown(id string, fields rules.Fields) (itemWire, error) {
	wire, err := wireRow(id, fields)
	if err != nil {
		return itemWire{}, errRowMalformed()
	}
	return wire, nil
}

func (u unit) pendingSync(ctx context.Context, call apix.Call, _ struct{}) (pendingSyncWire, error) {
	pending, synced, err := u.p.Reader.PendingSync(ctx, call)
	if err != nil {
		return pendingSyncWire{}, known(err)
	}
	return pendingSyncWire{PendingExport: wireRows(unlocked(pending), false), SyncedItems: wireRows(unlocked(synced), false)}, nil
}

func unlocked(rows []rules.Row) []rules.Row {
	out := make([]rules.Row, 0, len(rows))
	for _, row := range rows {
		if !row.Fields.Locked() {
			out = append(out, row)
		}
	}
	return out
}

const (
	headerTruncated = "X-Omi-List-Truncated"
	// minimumWindowsBuild is the oldest Windows build the task list still serves when the
	// stale-client refusal is on (backend/utils/action_items_list_guard.py).
	minimumWindowsBuild = "omi-windows/1.0.35"
)

func cacheHeaders(etag string) map[string]string {
	return map[string]string{"ETag": etag, "Cache-Control": "private, no-cache"}
}

// screenClient refuses or throttles the stale hot-loop client build before any read. Any
// other client, known or not, passes untouched.
func (u unit) screenClient(ctx context.Context, call apix.Call, userAgent string) error {
	if rules.ClassifyClient(userAgent) != rules.ClientStaleWindows {
		return nil
	}
	if u.cfg.RefuseStaleClient {
		return &apix.Error{Status: 426, Reason: ReasonStaleClient, Detail: map[string]string{
			"error":                   "upgrade_required",
			"minimum_supported_build": minimumWindowsBuild,
			"message": "This Omi for Windows build is no longer supported for the task list. " +
				"Update to a current Omi for Windows release to continue seeing your tasks.",
		}}
	}
	allowed, retryAfter, limit := u.p.Throttle.HotClient(ctx, call)
	if allowed {
		return nil
	}
	return &apix.Error{
		Status: 429, Reason: ReasonHotClient, Detail: fmt.Sprintf("Rate limit exceeded. Try again in %ds.", retryAfter),
		Header: map[string]string{
			"X-RateLimit-Limit": strconv.Itoa(limit), "X-RateLimit-Remaining": "0",
			"Retry-After": strconv.Itoa(max(1, retryAfter)),
		},
	}
}

func (u unit) list(ctx context.Context, call apix.Call, req listRequest) (apix.Output, error) {
	if req.start != nil && req.end != nil && req.start.After(*req.end) {
		return apix.Output{}, errInvalidRange("start_date", "end_date")
	}
	if req.dueStart != nil && req.dueEnd != nil && req.dueStart.After(*req.dueEnd) {
		return apix.Output{}, errInvalidRange("due_start_date", "due_end_date")
	}
	if refused := u.screenClient(ctx, call, req.userAgent); refused != nil {
		return apix.Output{}, refused
	}
	// Only the unfiltered listing is cached. The version is pinned before the read, so a
	// page computed before a concurrent write is never stored under the version it created.
	key := PageKey{Limit: req.limit, Offset: req.offset, Completed: req.completed}
	cacheable := req.conversationID == nil && req.start == nil && req.end == nil && req.dueStart == nil && req.dueEnd == nil
	var pinned int64
	if cacheable {
		pinned, cacheable = u.p.Cache.ListVersion(ctx, call)
	}
	if cacheable {
		if etag, cached, hit := u.p.Cache.LoadPage(ctx, call, pinned, key); hit {
			if rules.IfNoneMatch(req.ifNoneMatch, etag) {
				return apix.Output{Status: 304, Header: cacheHeaders(etag)}, nil
			}
			return apix.Output{Body: json.RawMessage(cached), Header: cacheHeaders(etag)}, nil
		}
	}
	result, err := u.p.Reader.List(ctx, call, ListQuery{
		ConversationID: req.conversationID, Completed: req.completed, Start: req.start, End: req.end,
		DueStart: req.dueStart, DueEnd: req.dueEnd, Limit: req.limit + 1, Offset: req.offset,
		Budget: u.budget(u.cfg.Clock.Now()),
	})
	if err != nil {
		return apix.Output{}, known(err)
	}
	page := rules.Paginate(result.Rows, req.limit, result.Truncated)
	wire := listWire{ActionItems: wireRows(page.Rows, true), HasMore: page.HasMore, Truncated: page.Truncated}
	if page.Truncated {
		// A page the budget cut short is not the answer for this version: it gets no entity
		// tag and is never cached.
		return apix.Output{Body: wire, Header: map[string]string{headerTruncated: "true"}}, nil
	}
	encoded, err := json.Marshal(wire)
	if err != nil {
		return apix.Output{}, fmt.Errorf("encode list page: %w", err)
	}
	etag, err := ETag(encoded)
	if err != nil {
		return apix.Output{}, err
	}
	if cacheable {
		u.p.Cache.StorePage(ctx, call, pinned, key, etag, encoded)
	}
	return apix.Output{Body: json.RawMessage(encoded), Header: cacheHeaders(etag)}, nil
}

func (u unit) search(ctx context.Context, call apix.Call, req searchRequest) (itemsWire, error) {
	ids, err := u.p.Search.Search(ctx, call, req.query, req.limit)
	if err != nil {
		return itemsWire{}, err
	}
	if len(ids) == 0 {
		return itemsWire{ActionItems: []itemWire{}}, nil
	}
	found, err := u.p.Reader.GetMany(ctx, call, ids)
	if err != nil {
		return itemsWire{}, known(err)
	}
	rows := make([]rules.Row, 0, len(ids))
	for i, fields := range found {
		if admit(fields != nil, fields) == nil {
			rows = append(rows, rules.Row{ID: ids[i], Fields: fields})
		}
	}
	return itemsWire{ActionItems: wireRows(rows, false)}, nil
}

func (u unit) ids(ctx context.Context, call apix.Call, completed *bool) (apix.Output, error) {
	ids, truncated, err := u.p.Reader.IDs(ctx, call, completed, u.budget(u.cfg.Clock.Now()))
	if err != nil {
		return apix.Output{}, known(err)
	}
	out := apix.Output{Body: idsWire{IDs: append([]string{}, ids...), CompletedScope: completed}}
	if truncated {
		out.Header = map[string]string{headerTruncated: "true"}
	}
	return out, nil
}

// gate is the conversation routes' access check: 404 for a conversation the caller cannot
// see, 402 for one that needs a paid plan.
func (u unit) gate(ctx context.Context, call apix.Call, conversationID string) error {
	state, err := u.p.Conversations.Conversation(ctx, call, conversationID)
	if err != nil {
		return known(err)
	}
	if !state.Visible {
		return errConversationNotFound()
	}
	if state.Locked {
		return errConversationLocked()
	}
	return nil
}

func (u unit) conversationItems(ctx context.Context, call apix.Call, conversationID string) (conversationItemsWire, error) {
	if refused := u.gate(ctx, call, conversationID); refused != nil {
		return conversationItemsWire{}, refused
	}
	result, err := u.p.Reader.List(ctx, call, ListQuery{ConversationID: &conversationID})
	if err != nil {
		return conversationItemsWire{}, known(err)
	}
	return conversationItemsWire{ActionItems: wireRows(result.Rows, false), ConversationID: conversationID}, nil
}

func (u unit) conversationCount(ctx context.Context, call apix.Call, conversationID string) (countsWire, error) {
	if refused := u.gate(ctx, call, conversationID); refused != nil {
		return countsWire{}, refused
	}
	counts, err := u.p.Reader.Count(ctx, call, conversationID)
	if err != nil {
		return countsWire{}, known(err)
	}
	return countsWire{Total: counts.Total, Completed: counts.Completed, Incomplete: counts.Incomplete}, nil
}

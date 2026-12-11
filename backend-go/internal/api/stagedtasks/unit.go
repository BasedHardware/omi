package stagedtasks

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Unit declares the draft's read and retired compatibility routes.
func Unit(reader Reader, clk clock.Clock) (apix.Unit, error) {
	if reader == nil || clk == nil {
		return apix.Unit{}, errors.New("staged tasks require a reader and clock")
	}
	u := unit{reader: reader, clock: clk}
	return apix.Unit{Name: "staged-tasks", Reasons: []apix.Reason{"candidate_missing"}, Routes: []apix.Route{
		route("GET", "/v1/staged-tasks", apix.BodyNone, u.staged),
		route("POST", "/v1/staged-tasks/migrate", apix.BodyNone, retiredMigration),
		route("POST", "/v1/staged-tasks/migrate-conversation-items", apix.BodyNone, retiredConversationMigration),
		route("POST", "/v1/action-items/restore-legacy-conversation-items", apix.BodyNone, retiredConversations),
		route("GET", "/v1/candidates", apix.BodyNone, u.candidates),
		route("GET", "/v1/candidates/control", apix.BodyNone, u.control),
		route("GET", "/v1/candidates/{candidate_id}", apix.BodyNone, u.candidate),
		route("POST", "/v1/candidates/migrate-staged", 1<<20, u.inventory),
	}}, nil
}

type unit struct {
	reader Reader
	clock  clock.Clock
}

func route(method, pattern string, bytes int64, handler apix.HandlerFunc) apix.Route {
	return apix.Route{Method: method, Pattern: pattern, Handle: handler, Policy: apix.Policy{
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: bytes,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems,
	}}
}

func query(in apix.Input, name string) string {
	values := in.Query(name)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

func invalid(source, name, kind string, received any) *apix.Error {
	return apix.Invalid(apix.Issue{Type: kind, Loc: []any{source, name}, Input: received})
}

func integer(in apix.Input, name string, fallback, low, high int) (int, error) {
	if len(in.Query(name)) == 0 {
		return fallback, nil
	}
	raw := query(in, name)
	value, err := strconv.Atoi(raw)
	switch {
	case err != nil:
		return 0, invalid("query", name, "int_parsing", raw)
	case value < low:
		return 0, invalid("query", name, "greater_than_equal", raw)
	case value > high:
		return 0, invalid("query", name, "less_than_equal", raw)
	default:
		return value, nil
	}
}

func pageArgs(in apix.Input, maxLimit int) (int, int, error) {
	limit, err := integer(in, "limit", 100, 1, maxLimit)
	if err != nil {
		return 0, 0, err
	}
	offset, err := integer(in, "offset", 0, 0, int(^uint(0)>>1))
	return limit, offset, err
}

func (u unit) staged(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	limit, offset, err := pageArgs(in, 1000)
	if err != nil {
		return apix.Output{}, err
	}
	legacy, candidates, err := u.reader.Projection(ctx, call)
	if err != nil {
		return apix.Output{}, err
	}
	items := projection(legacy, candidates)
	start := min(offset, len(items))
	length := min(limit, len(items)-start)
	return apix.Output{Body: Document{"items": items[start : start+length], "has_more": len(items)-start > length}}, nil
}

func retiredMigration(context.Context, apix.Call, apix.Input) (apix.Output, error) {
	return apix.Output{Body: Document{"status": "legacy task migration retired; no action taken"}}, nil
}

func conversationReceipt(in apix.Input) (Document, error) {
	if _, err := integer(in, "limit", 50, 1, 100); err != nil {
		return nil, err
	}
	cursor := query(in, "cursor")
	if length := utf8.RuneCountInString(cursor); len(in.Query("cursor")) != 0 && (length == 0 || length > 256) {
		return nil, invalid("query", "cursor", "string_length", cursor)
	}
	return Document{"status": "ok", "restored": 0, "skipped_existing": 0, "has_more": false, "next_cursor": nil}, nil
}

func retiredConversations(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
	receipt, err := conversationReceipt(in)
	return apix.Output{Body: receipt}, err
}

func retiredConversationMigration(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
	receipt, err := conversationReceipt(in)
	if err != nil {
		return apix.Output{}, err
	}
	receipt["migrated"], receipt["deleted"] = 0, 0
	return apix.Output{Body: receipt}, nil
}

func (u unit) control(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
	generation, err := u.reader.Control(ctx, call)
	mode := "read"
	if err != nil {
		mode, generation = "off", 0
	}
	return apix.Output{Body: Document{"workflow_mode": mode, "account_generation": generation}}, nil
}

func (u unit) candidate(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	row, err := u.reader.Candidate(ctx, call, in.Path("candidate_id"))
	if err != nil {
		return apix.Output{}, err
	}
	if row == nil {
		return apix.Output{}, &apix.Error{Status: 404, Reason: "candidate_missing", Detail: "Candidate not found"}
	}
	return apix.Output{Body: row}, nil
}

func (u unit) candidates(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	limit, offset, err := pageArgs(in, 500)
	if err != nil {
		return apix.Output{}, err
	}
	status := query(in, "status")
	if len(in.Query("status")) != 0 && !slices.Contains([]string{"pending", "accepted", "rejected", "expired"}, status) {
		return apix.Output{}, invalid("query", "status", "enum", status)
	}
	if len(in.Query("surface")) != 0 {
		surface := query(in, "surface")
		if surface != "suggested" {
			return apix.Output{}, invalid("query", "surface", "literal_error", surface)
		}
		return u.suggested(ctx, call, limit)
	}
	page, err := u.reader.Candidates(ctx, call, status, limit, offset)
	if err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: Document{"candidates": page.Rows, "has_more": page.More}}, nil
}

func (u unit) inventory(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	request := struct {
		After *string `json:"after_id"`
		Limit int     `json:"limit"`
	}{Limit: 500}
	if err := json.Unmarshal(in.Body, &request); err != nil {
		return apix.Output{}, apix.BadJSON(0)
	}
	if request.Limit < 1 || request.Limit > 500 {
		return apix.Output{}, invalid("body", "limit", "value_error", request.Limit)
	}
	var after string
	if request.After != nil {
		after = *request.After
	}
	generation, ids, err := u.reader.Inventory(ctx, call, after, request.Limit)
	if err != nil {
		return apix.Output{}, err
	}
	checkpoint := request.After
	if len(ids) != 0 {
		checkpoint = &ids[len(ids)-1]
	}
	return apix.Output{Body: Document{
		"workflow_mode": "read", "account_generation": generation, "dry_run": true,
		"scanned": len(ids), "unchanged": len(ids), "created": 0, "reconciled": 0, "failed": 0,
		"failure_ids": []string{}, "checkpoint": checkpoint,
	}}, nil
}

func (u unit) suggested(ctx context.Context, call apix.Call, limit int) (apix.Output, error) {
	now := u.clock.Now()
	rows, overrides, err := u.reader.Suggested(ctx, call, now)
	if err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: Document{"candidates": suggested(rows, overrides, now, limit), "has_more": false}}, nil
}

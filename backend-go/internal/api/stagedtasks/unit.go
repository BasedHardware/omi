package stagedtasks

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Unit declares the draft's read and retired compatibility routes.
func Unit(reader Reader, clk clock.Clock) (apix.Unit, error) {
	if reader == nil || clk == nil {
		return apix.Unit{}, errors.New("staged tasks require a reader and clock")
	}
	// The retired POSTs return fixed receipts and migrate-staged only inventories IDs.
	u := unit{reader: reader, clock: clk}
	return apix.Unit{Name: "staged-tasks", Reasons: []apix.Reason{"candidate_missing", "invalid_staged_score", "task_scan_limit", "deletion_check_failed"}, Routes: []apix.Route{
		route(apix.EffectReadWithCache, "GET", "/v1/staged-tasks", apix.BodyNone, u.staged),
		route(apix.EffectPureRead, "POST", "/v1/staged-tasks/migrate", apix.BodyNone, retiredMigration),
		route(apix.EffectPureRead, "POST", "/v1/staged-tasks/migrate-conversation-items", apix.BodyNone, retiredConversationMigration),
		route(apix.EffectPureRead, "POST", "/v1/action-items/restore-legacy-conversation-items", apix.BodyNone, retiredConversations),
		route(apix.EffectPureRead, "GET", "/v1/candidates", apix.BodyNone, u.candidates),
		route(apix.EffectPureRead, "GET", "/v1/candidates/control", apix.BodyNone, u.control),
		route(apix.EffectPureRead, "GET", "/v1/candidates/{candidate_id}", apix.BodyNone, u.candidate),
		route(apix.EffectPureRead, "POST", "/v1/candidates/migrate-staged", 1<<20, u.inventory),
	}}, nil
}

type unit struct {
	reader Reader
	clock  clock.Clock
}

func route(effect apix.Effect, method, pattern string, bytes int64, handler apix.HandlerFunc) apix.Route {
	return apix.Route{Method: method, Pattern: pattern, Handle: handler, Policy: apix.Policy{
		Effect: effect,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: bytes, JSONBody: bytes != apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems,
	}}
}

func (u unit) staged(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	var checks validation
	limit := checks.integer(in, "limit", 100, 1, 1000)
	offset := checks.offset(in)
	if len(checks) != 0 {
		return apix.Output{}, apix.Invalid(checks...)
	}
	legacy, candidates, err := u.reader.Projection(ctx, call)
	if err != nil {
		return apix.Output{}, err
	}
	items := projection(legacy, candidates)
	start := min(offset, len(items))
	length := min(limit, len(items)-start)
	page := items[start : start+length]
	// Python sorts the stored values and slices the page before StagedTask
	// validates its integer score. A fractional score outside the page is harmless.
	for _, item := range page {
		if score, ok := item["relevance_score"].(float64); ok {
			if score >= 0x1p63 || float64(int64(score)) != score {
				return apix.Output{}, &apix.Error{Status: 500, Reason: "invalid_staged_score",
					Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
			}
			item["relevance_score"] = int64(score)
		}
	}
	return apix.Output{Body: Document{"items": page, "has_more": len(items)-start > length}}, nil
}

func retiredMigration(context.Context, apix.Call, apix.Input) (apix.Output, error) {
	return apix.Output{Body: Document{"status": "legacy task migration retired; no action taken"}}, nil
}

func conversationReceipt(in apix.Input) (Document, error) {
	var checks validation
	checks.integer(in, "limit", 50, 1, 100)
	if cursor, present := query(in, "cursor"); present {
		checks.length("query", "cursor", cursor, 256)
	}
	if len(checks) != 0 {
		return nil, apix.Invalid(checks...)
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
	var checks validation
	status, present := query(in, "status")
	if present && !slices.Contains([]string{"pending", "accepted", "rejected", "expired"}, status) {
		checks.add("query", "status", "enum", "Input should be 'pending', 'accepted', 'rejected' or 'expired'", status)
	}
	limit := checks.integer(in, "limit", 100, 1, 500)
	offset := checks.offset(in)
	surface, present := query(in, "surface")
	if present && surface != "suggested" {
		checks.add("query", "surface", "literal_error", "Input should be 'suggested'", surface)
	}
	if len(checks) != 0 {
		return apix.Output{}, apix.Invalid(checks...)
	}
	if present {
		return u.suggested(ctx, call, limit)
	}
	page, err := u.reader.Candidates(ctx, call, status, limit, offset)
	if err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: Document{"candidates": page.Rows, "has_more": page.More}}, nil
}

func (u unit) inventory(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	request, err := decodeInventory(in.Body)
	if err != nil {
		return apix.Output{}, err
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

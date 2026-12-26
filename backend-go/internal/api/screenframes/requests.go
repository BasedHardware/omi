package screenframes

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type statusInput struct {
	id         string
	generation int64
}

type pendingInput struct {
	device Device
	limit  int
}

type stateInput struct {
	id     string
	update StateUpdate
}

type promotionInput struct {
	id        string
	promotion Promotion
}

func decodeCreate(in apix.Input) (CreateRequest, *apix.Error) {
	req, err := decodeJSON[CreateRequest](in, true)
	if err != nil {
		return req, err
	}
	if err := validDevice(in, req.Device); err != nil {
		return req, err
	}
	if !textLength(req.Dedupe, 1, 256) || !optional(req.Conversation, 256) || !optional(req.Screenshot, 256) {
		return req, issue("body", "dedupe_key", "value_error", "Invalid request identifiers")
	}
	if req.TTL != nil && (*req.TTL < 1 || *req.TTL > MaxTTLSeconds) {
		return req, issue("body", "requested_ttl_seconds", "value_error", "Invalid request TTL")
	}
	req.ID, req.Dedupe = strings.TrimSpace(req.ID), strings.TrimSpace(req.Dedupe)
	return req, nil
}

func decodeStatus(in apix.Input) (statusInput, *apix.Error) {
	id, err := requestID(in)
	if err != nil {
		return statusInput{}, err
	}
	generation, err := queryInt(in, "account_generation", 0, 0, math.MaxInt64)
	return statusInput{id, generation}, err
}

func decodePending(in apix.Input) (pendingInput, *apix.Error) {
	id, issues := apix.QueryString(in, "device_id")
	if issues != nil {
		return pendingInput{}, apix.Invalid(issues...)
	}
	if !textLength(id, 1, 256) {
		i := apix.Issue{Loc: []any{"query", "device_id"}, Input: id, Type: "string_too_long", Msg: "String should have at most 256 characters"}
		if id == "" {
			i.Type = "string_too_short"
			i.Msg = "String should have at least 1 character"
		}
		return pendingInput{}, apix.Invalid(i)
	}
	generation, err := queryInt(in, "account_generation", 0, 0, math.MaxInt64)
	if err != nil {
		return pendingInput{}, err
	}
	limit, err := queryInt(in, "limit", BatchLimit, 1, BatchLimit)
	return pendingInput{Device{id, generation}, int(limit)}, err
}

func decodeState(in apix.Input) (stateInput, *apix.Error) {
	id, err := requestID(in)
	if err != nil {
		return stateInput{}, err
	}
	update, err := decodeJSON[StateUpdate](in, true)
	if err != nil {
		return stateInput{}, err
	}
	if err := validDevice(in, update.Device); err != nil {
		return stateInput{}, err
	}
	if !update.State.Valid() {
		const expected = "'requested', 'claimed', 'uploaded', 'attached', 'offline', 'pruned', 'failed', 'expired' or 'cancelled'"
		var fields map[string]json.RawMessage
		if err := json.Unmarshal(in.Body, &fields); err != nil {
			return stateInput{}, apix.BadJSON(0)
		}
		if fields["state"] == nil {
			return stateInput{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", "state"}, Msg: "Field required", Input: fields})
		}
		return stateInput{}, apix.Invalid(apix.Issue{Type: "enum", Loc: []any{"body", "state"}, Input: fields["state"], Msg: "Input should be " + expected, Context: map[string]any{"expected": expected}})
	}
	if !optional(update.Reason, 240) || !optional(update.ContentType, 100) ||
		!optional(update.Storage, 256) || update.Bytes < 0 || update.Bytes > MaxUploadBytes {
		return stateInput{}, issue("body", "state", "value_error", "Invalid state update")
	}
	update.Reason, update.Storage, update.ContentType = trim(update.Reason), trim(update.Storage), trim(update.ContentType)
	if update.Storage != nil && (!Opaque(*update.Storage) || strings.Contains(*update.Storage, ":")) {
		return stateInput{}, issue("body", "storage_id", "value_error", "Invalid storage identifier")
	}
	return stateInput{id, update}, nil
}

func decodePromotion(in apix.Input) (promotionInput, *apix.Error) {
	id, err := requestID(in)
	if err != nil {
		return promotionInput{}, err
	}
	req, err := decodeJSON[Promotion](in, true)
	if err != nil {
		return promotionInput{}, err
	}
	if err := validDevice(in, req.Device); err != nil {
		return promotionInput{}, err
	}
	if !Opaque(req.Conversation) || !textLength(req.Conversation, 1, 256) {
		return promotionInput{}, issue("body", "conversation_id", "value_error", "Invalid conversation identifier")
	}
	return promotionInput{id, req}, nil
}

func (s service) create(ctx context.Context, call apix.Call, req CreateRequest) (Envelope, error) {
	out, err := s.Requests.Create(ctx, call, req)
	return out, requestError(err, 400, "frame_request_invalid_parameters")
}

func (s service) status(ctx context.Context, call apix.Call, req statusInput) (Envelope, error) {
	out, err := s.Requests.Status(ctx, call, req.id, req.generation)
	return Envelope{Request: out}, requestError(err, 409, "frame_request_state_conflict")
}

type batch struct {
	Requests []FrameRequest `json:"requests"`
}

func (s service) pending(ctx context.Context, call apix.Call, req pendingInput) (batch, error) {
	out, err := s.Requests.Pending(ctx, call, req.device, req.limit, false)
	return batch{Requests: out}, requestError(err, 400, "frame_request_invalid_parameters")
}

func (s service) transition(ctx context.Context, call apix.Call, req stateInput) (Envelope, error) {
	out, err := s.Requests.Transition(ctx, call, req.id, req.update)
	return Envelope{Request: out}, requestError(err, 409, "frame_request_state_conflict")
}

func requestError(err error, conflictStatus int, conflict string) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, ErrGeneration):
		return refusal(404, reasonMissing, "frame_requests_unavailable")
	case errors.Is(err, ErrMissing):
		return refusal(404, reasonMissing, "frame_request_not_found")
	case errors.Is(err, ErrDevice):
		return refusal(403, reasonOwner, "frame_request_owner_mismatch")
	case errors.Is(err, ErrConflict):
		return refusal(conflictStatus, reasonConflict, conflict)
	default:
		return unavailable(err)
	}
}

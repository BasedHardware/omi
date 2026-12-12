package stagedtasks

import (
	"context"
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// TerminalStatus is the outcome of a Candidate-only resolution.
type TerminalStatus string

// Candidate-only terminal statuses.
const (
	Rejected TerminalStatus = "rejected"
	Expired  TerminalStatus = "expired"
)

var (
	// ErrResolutionMissing is returned when the Candidate does not exist.
	ErrResolutionMissing = errors.New("candidate or task not found")
	// ErrResolutionGeneration is returned when the request's generation is stale.
	ErrResolutionGeneration = errors.New("account generation mismatch")
)

// ResolutionConflictError carries a closed, client-visible reason for refusal.
type ResolutionConflictError string

func (e ResolutionConflictError) Error() string { return string(e) }

// Resolution is one request to resolve an existing Candidate.
type Resolution struct {
	CandidateID string
	Generation  int64
	Status      TerminalStatus
	Reason      string
}

// ResolutionReceipt is the persisted decision returned on both write and replay.
type ResolutionReceipt struct {
	ID            string
	ResolvedAt    time.Time
	NewlyResolved bool
}

// ResolutionStore pre-checks workflow control and performs the fenced decision.
type ResolutionStore interface {
	ResolutionGeneration(context.Context, apix.Call) (int64, error)
	Resolve(context.Context, apix.Call, Resolution) (ResolutionReceipt, error)
}

const generationHeader = "X-Account-Generation"

// WithResolution adds C3 and C4 to the staged-tasks unit.
func WithResolution(unit apix.Unit, store ResolutionStore) (apix.Unit, error) {
	if store == nil || unit.Name != "staged-tasks" {
		return apix.Unit{}, errors.New("candidate resolution requires the staged-tasks unit and a resolution store")
	}
	unit.Routes = append(slices.Clip(unit.Routes),
		resolutionRoute(store, "reject", Rejected),
		resolutionRoute(store, "expire", Expired),
	)
	unit.Reasons = append(slices.Clip(unit.Reasons), "candidate_resolution_missing", "candidate_resolution_conflict")
	return unit, nil
}

func resolutionRoute(store ResolutionStore, action string, status TerminalStatus) apix.Route {
	resolution := route(apix.EffectMutation, "POST", "/v1/candidates/{candidate_id}/"+action, 1<<20,
		func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
			return resolveRequest(ctx, call, in, store, status)
		})
	resolution.Policy.Headers = []string{generationHeader}
	return resolution
}

func resolveRequest(ctx context.Context, call apix.Call, in apix.Input, store ResolutionStore, status TerminalStatus) (apix.Output, error) {
	request, issues, err := decodeResolution(in, status)
	if err != nil {
		return apix.Output{}, err
	}
	if len(issues) != 0 {
		return apix.Output{}, apix.Invalid(issues...)
	}
	generation, err := store.ResolutionGeneration(ctx, call)
	if err != nil {
		return apix.Output{}, err
	}
	if request.Generation != generation {
		return apix.Output{}, resolutionError(ErrResolutionGeneration)
	}
	receipt, err := store.Resolve(ctx, call, request)
	if err != nil {
		return apix.Output{}, resolutionError(err)
	}
	return apix.Output{Body: resolutionBody(request, receipt)}, nil
}

func resolutionError(err error) error {
	switch {
	case errors.Is(err, ErrResolutionMissing):
		return &apix.Error{Status: 404, Reason: "candidate_resolution_missing", Detail: "Candidate or task not found"}
	case errors.Is(err, ErrResolutionGeneration):
		return &apix.Error{Status: 409, Reason: "candidate_resolution_conflict", Detail: "Account generation mismatch"}
	default:
		if conflict, ok := errors.AsType[ResolutionConflictError](err); ok {
			return &apix.Error{Status: 409, Reason: "candidate_resolution_conflict", Detail: conflict.Error()}
		}
		return err
	}
}

func resolutionBody(request Resolution, receipt ResolutionReceipt) Document {
	return Document{
		"candidate_id": request.CandidateID, "status": request.Status, "receipt_id": receipt.ID,
		"newly_resolved": receipt.NewlyResolved, "resolved_at": receipt.ResolvedAt,
		"task_id": nil, "workstream_id": nil, "creation_receipt": nil,
	}
}

func resolutionGeneration(raw string) (int64, string, string) {
	n, kind := parseInt(raw)
	switch {
	case kind == "int_parsing_size":
		return 0, kind, "Unable to parse input string as an integer, exceeded maximum size"
	case kind != "":
		return 0, kind, "Input should be a valid integer, unable to parse string as an integer"
	case n < 0:
		return 0, "greater_than_equal", "Input should be greater than or equal to 0"
	case int64(n) == math.MaxInt64:
		whole, _, _ := strings.Cut(strings.TrimSpace(raw), ".")
		if _, err := strconv.ParseInt(strings.ReplaceAll(whole, "_", ""), 10, 64); err != nil {
			// A valid Python integer larger than Firestore's range cannot match a stored generation.
			return -1, "", ""
		}
	}
	return int64(n), "", ""
}

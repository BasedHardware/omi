package stagedtaskstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const controlCollection = "task_intelligence_control"

var (
	errMalformedControl   = errors.New("staged tasks: malformed workflow control")
	errMalformedCandidate = errors.New("staged tasks: malformed Candidate")
)

// ResolutionStore implements Candidate-only resolution with cache invalidation.
type ResolutionStore struct {
	docs  *docstore.Store
	redis *redisx.Client
	clock clock.Clock
}

// NewResolution constructs the Candidate-only writer without performing I/O.
func NewResolution(docs *docstore.Store, redis *redisx.Client, clk clock.Clock) (*ResolutionStore, error) {
	if docs == nil || redis == nil || clk == nil {
		return nil, errors.New("candidate resolution requires Firestore, Redis and a clock")
	}
	return &ResolutionStore{docs: docs, redis: redis, clock: clk}, nil
}

type workflowControl struct {
	mode       string
	generation int64
}

// ResolutionGeneration applies the tolerant workflow-control policy before a write.
func (s *ResolutionStore) ResolutionGeneration(ctx context.Context, live apix.Call) (int64, error) {
	uid := live.Tenant()
	ref, err := docstore.Doc("users", uid, controlCollection, "state")
	if err != nil {
		return 0, err
	}
	var generation int64
	err = s.docs.FencedRead(ctx, live, uid, func(tx *docstore.Tx) error {
		control, readErr := readWorkflowControl(tx, ref)
		if errors.Is(readErr, errMalformedControl) {
			generation = 0
			return nil
		}
		generation = control.generation
		return readErr
	})
	return generation, err
}

func readWorkflowControl(tx *docstore.Tx, ref docstore.Ref) (workflowControl, error) {
	var fields map[string]any
	if _, err := tx.Get(ref, &fields); err != nil {
		return workflowControl{}, err
	}
	return parseWorkflowControl(fields)
}

func parseWorkflowControl(fields map[string]any) (workflowControl, error) {
	control := workflowControl{mode: "off"}
	for key, value := range fields {
		switch key {
		case "chat_first_ui_enabled":
		case "workflow_mode":
			mode, ok := value.(string)
			if !ok || !oneOf(mode, "off", "shadow", "write", "read") {
				return workflowControl{}, errMalformedControl
			}
			control.mode = mode
		case "account_generation":
			generation, ok := storedInt(value)
			if !ok || generation < 0 {
				return workflowControl{}, errMalformedControl
			}
			control.generation = generation
		default:
			return workflowControl{}, errMalformedControl
		}
	}
	return control, nil
}

type resolutionRefs struct {
	control, candidate, claim docstore.Ref
}

// Resolve performs the entire Candidate decision in one tenant transaction.
func (s *ResolutionStore) Resolve(ctx context.Context, live apix.Call, request stagedtasks.Resolution) (stagedtasks.ResolutionReceipt, error) {
	var receipt stagedtasks.ResolutionReceipt
	if request.Status != stagedtasks.Rejected && request.Status != stagedtasks.Expired {
		return receipt, errors.New("staged tasks: unsupported resolution")
	}
	uid := live.Tenant()
	candidate, err := docstore.Doc("users", uid, "candidates", request.CandidateID)
	if errors.Is(err, docstore.ErrPath) {
		return receipt, stagedtasks.ErrResolutionMissing
	}
	if err != nil {
		return receipt, err
	}
	control, err := docstore.Doc("users", uid, controlCollection, "state")
	if err != nil {
		return receipt, err
	}
	claim, err := docstore.Doc("users", uid, "candidate_resolution_claims", request.CandidateID)
	if err != nil {
		return receipt, err
	}
	if liveErr := live.Err(); liveErr != nil {
		return receipt, liveErr
	}
	if ctxErr := ctx.Err(); ctxErr != nil {
		return receipt, ctxErr
	}

	defer s.beginCandidateWrite(ctx, uid)()
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	refs := resolutionRefs{control: control, candidate: candidate, claim: claim}
	err = s.docs.Fenced(ctx, live, uid, func(tx *docstore.Tx) error {
		var resolveErr error
		receipt, resolveErr = resolveCandidate(tx, refs, request, now)
		return resolveErr
	})
	if err != nil {
		return stagedtasks.ResolutionReceipt{}, err
	}
	return receipt, nil
}

func resolveCandidate(tx *docstore.Tx, refs resolutionRefs, request stagedtasks.Resolution, now time.Time) (stagedtasks.ResolutionReceipt, error) {
	var receipt stagedtasks.ResolutionReceipt
	control, err := readWorkflowControl(tx, refs.control)
	if err != nil {
		return receipt, err
	}
	if control.generation != request.Generation {
		return receipt, stagedtasks.ErrResolutionGeneration
	}
	var fields map[string]any
	found, err := tx.Get(refs.candidate, &fields)
	if err != nil {
		return receipt, err
	}
	if !found {
		return receipt, stagedtasks.ErrResolutionMissing
	}
	generation, ok := storedInt(fields["account_generation"])
	row := candidateDocument(fields, generation)
	status, validStatus := row["status"].(string)
	if !ok || generation < 0 || !validStatus {
		return receipt, errMalformedCandidate
	}
	if generation != request.Generation {
		return receipt, stagedtasks.ErrResolutionGeneration
	}

	receipt.ID = receiptID(request)
	if status == string(request.Status) {
		resolvedAt, ok := row["resolved_at"].(time.Time)
		if !ok {
			return receipt, errMalformedCandidate
		}
		receipt.ResolvedAt = resolvedAt
		return receipt, nil
	}
	if status != "pending" {
		return receipt, stagedtasks.ResolutionConflictError("Candidate already " + status)
	}
	var claim map[string]any
	if _, err := tx.Get(refs.claim, &claim); err != nil {
		return receipt, err
	}
	if claimBlocksResolution(claim, now) {
		return receipt, stagedtasks.ResolutionConflictError("Candidate resolution is already claimed")
	}
	reason := request.Reason
	if reason == "" {
		reason = string(request.Status)
	}
	receipt.ResolvedAt, receipt.NewlyResolved = now, true
	return receipt, tx.Update(refs.candidate, map[string]any{
		"status": string(request.Status), "resolution_reason": reason, "resolved_at": now, "expires_at": nil,
	})
}

func claimBlocksResolution(fields map[string]any, now time.Time) bool {
	lease, hasLease := fields["lease_expires_at"].(time.Time)
	return fields["status"] == "active" && (fields["phase"] == "mutation_started" || hasLease && lease.After(now))
}

func receiptID(request stagedtasks.Resolution) string {
	material := strings.Join([]string{request.CandidateID, strconv.FormatInt(request.Generation, 10), string(request.Status)}, "\x1f")
	sum := sha256.Sum256([]byte(material))
	return "receipt_" + hex.EncodeToString(sum[:16])
}

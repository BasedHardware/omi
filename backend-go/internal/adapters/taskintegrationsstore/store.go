// Package taskintegrationsstore persists task intelligence records through the account fence.
package taskintegrationsstore

import (
	"context"
	"errors"
	"log/slog"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

const (
	control       = "task_intelligence_control"
	integrations  = "task_integrations"
	interventions = "task_interventions"
	feedback      = "task_feedback"
	outcomes      = "task_outcomes"
	overrides     = "task_attention_overrides"
	decisions     = "task_recommendation_decisions"
	receipts      = "task_snapshot_receipts"
)

// Domain refusals use the Python routes' public error categories.
var (
	ErrGeneration      = errors.New("task intelligence generation mismatch")
	ErrConflict        = errors.New("task intelligence idempotency conflict")
	ErrStale           = errors.New("stale task snapshot")
	ErrInvalidWindow   = errors.New("invalid task snapshot or intervention window")
	ErrIntervention    = errors.New("task intervention not found")
	ErrChain           = errors.New("task attribution chain not found")
	ErrEvaluation      = errors.New("task evaluation not found")
	ErrHidden          = errors.New("task evaluation is not visible")
	ErrDeviceMissing   = errors.New("task device binding required")
	ErrDeviceMismatch  = errors.New("task device binding mismatch")
	ErrMalformed       = errors.New("invalid stored task intelligence record")
	ErrPeerUnavailable = errors.New("task intelligence peer port unavailable")
)

// CandidateResult is the set of links a Candidate can grant to outcome attribution.
type CandidateResult struct {
	TaskID, WorkstreamID string
}

// SubjectReads runs the owning units' lookups in the caller's account-fenced snapshot.
// Absence is an empty result or false. These ports never write or open their own transaction.
type SubjectReads interface {
	Candidate(tx *docstore.Tx, uid, id string) (CandidateResult, error)
	TaskWorkstream(tx *docstore.Tx, uid, id string) (string, error)
	ArtifactExists(tx *docstore.Tx, uid, workstream, artifact string) (bool, error)
	OpenWorkstream(tx *docstore.Tx, uid, id string, generation int64) (bool, error)
}

// CandidateWrites owns downstream feedback effects. Both methods check generation and
// deletion in their write transaction. RejectPending is a no-op unless the Candidate
// is pending. CompleteTask replays using the key already-handled:{feedbackID}.
type CandidateWrites interface {
	RejectPending(context.Context, apix.Call, string, string, int64) error
	CompleteTask(context.Context, apix.Call, string, string, int64) (string, error)
}

// Store adapts the lane's Firestore collections. Peers are supplied at the composition root.
type Store struct {
	docs       *docstore.Store
	subjects   SubjectReads
	candidates CandidateWrites
	log        *slog.Logger
}

// New constructs the storage adapter without opening connections.
func New(docs *docstore.Store, subjects SubjectReads, candidates CandidateWrites, log *slog.Logger) *Store {
	return &Store{docs: docs, subjects: subjects, candidates: candidates, log: log}
}

// Mutation contains a validated Python-shaped request and its generation and replay key.
type Mutation struct {
	Generation int64
	Key        string
	Body       taskintegrations.Document
	Now        time.Time
}

type ownerTx struct {
	tx  *docstore.Tx
	uid string
}

func fenced[T any](ctx context.Context, call apix.Call, docs *docstore.Store, readOnly bool, run func(ownerTx) (T, error)) (T, error) {
	var result T
	operation := docs.Fenced
	if readOnly {
		operation = docs.FencedRead
	}
	uid := call.Tenant()
	err := operation(ctx, call, uid, func(tx *docstore.Tx) error {
		value, err := run(ownerTx{tx: tx, uid: uid})
		result = value
		return err
	})
	return result, err
}

func (o ownerTx) doc(collection, id string) (docstore.Ref, error) {
	return docstore.Doc("users", o.uid, collection, id)
}

func (o ownerTx) get(collection, id string) (taskintegrations.Document, error) {
	ref, err := o.doc(collection, id)
	if err != nil {
		return nil, err
	}
	return get(o.tx, ref)
}

func get(tx *docstore.Tx, ref docstore.Ref) (taskintegrations.Document, error) {
	var result taskintegrations.Document
	exists, err := tx.Get(ref, &result)
	if !exists || err != nil {
		return nil, err
	}
	if result == nil {
		result = taskintegrations.Document{}
	}
	return result, nil
}

func genText(generation int64) string { return strconv.FormatInt(generation, 10) }

func (o ownerTx) generation() (int64, error) {
	row, err := o.get(control, "state")
	if err != nil {
		return 0, err
	}
	return controlGeneration(row)
}

func controlGeneration(row taskintegrations.Document) (int64, error) {
	for field := range row {
		switch field {
		case "account_generation", "workflow_mode", "chat_first_ui_enabled":
		default:
			return 0, ErrMalformed
		}
	}
	if mode, present := row["workflow_mode"]; present {
		switch mode {
		case "off", "shadow", "write", "read":
		default:
			return 0, ErrMalformed
		}
	}
	value, present := row["account_generation"]
	if !present {
		return 0, nil
	}
	switch n := value.(type) {
	case int64:
		if n >= 0 {
			return n, nil
		}
	case string:
		if parsed, err := strconv.ParseInt(strings.TrimSpace(n), 10, 64); err == nil && parsed >= 0 {
			return parsed, nil
		}
	case bool:
		if n {
			return 1, nil
		}
		return 0, nil
	case float64:
		if n >= 0 && n < 1<<63 && float64(int64(n)) == n {
			return int64(n), nil
		}
	}
	return 0, ErrMalformed
}

func (o ownerTx) requireGeneration(want int64) error {
	got, err := o.generation()
	if err == nil && got != want {
		return ErrGeneration
	}
	return err
}

func storedModel(contract taskintegrations.Contract, document taskintegrations.Document) (taskintegrations.Document, error) {
	record, issues := taskintegrations.Validate(contract, taskintegrations.PublicFields(document))
	if len(issues) != 0 {
		return nil, ErrMalformed
	}
	return record, nil
}

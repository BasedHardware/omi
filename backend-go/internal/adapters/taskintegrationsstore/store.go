// Package taskintegrationsstore persists task intelligence records through the account fence.
package taskintegrationsstore

import (
	"context"
	"errors"
	"log/slog"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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

type ownerTx struct {
	tx  *docstore.Tx
	uid string
}

func fenced[T any](ctx context.Context, call apix.Call, docs *docstore.Store, run func(ownerTx) (T, error)) (T, error) {
	var result T
	uid := call.Tenant()
	err := docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error {
		value, err := run(ownerTx{tx: tx, uid: uid})
		result = value
		return err
	})
	return result, fenceError(err)
}

func fenceError(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return errors.Join(err, apix.ErrAccountErased)
	}
	return err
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
			return 0, taskintegrations.ErrMalformed
		}
	}
	if mode, present := row["workflow_mode"]; present {
		switch mode {
		case "off", "shadow", "write", "read":
		default:
			return 0, taskintegrations.ErrMalformed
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
		if parsed, err := taskintegrations.ParseGeneration(n); err == nil && parsed >= 0 {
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
	return 0, taskintegrations.ErrMalformed
}

func (o ownerTx) requireGeneration(want int64) error {
	got, err := o.generation()
	if err == nil && got != want {
		return taskintegrations.ErrGeneration
	}
	return err
}

func storedModel(contract taskintegrations.Contract, document taskintegrations.Document) (taskintegrations.Document, error) {
	record, issues := taskintegrations.Validate(contract, taskintegrations.PublicFields(document))
	if len(issues) != 0 {
		return nil, taskintegrations.ErrMalformed
	}
	return record, nil
}

type tenantReader struct{ docstore.TenantReadTx }

func readTenant[T any](ctx context.Context, call apix.Call, docs *docstore.Store, run func(tenantReader) (T, error)) (T, error) {
	var result T
	err := docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		value, err := run(tenantReader{tx})
		result = value
		return err
	})
	return result, fenceError(err)
}

func (o tenantReader) get(path ...string) (taskintegrations.Document, error) {
	var row taskintegrations.Document
	_, err := o.Get(path, &row)
	return row, err
}
func (o tenantReader) generation() (int64, error) {
	row, err := o.get(control, "state")
	if err != nil {
		return 0, err
	}
	return controlGeneration(row)
}

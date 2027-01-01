package workstreamstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const checkpointCollection = "continuation_checkpoints"

// UpsertCheckpoint preserves monotonic journal progress and pins each mutation key.
func (s *Store) UpsertCheckpoint(ctx context.Context, call apix.Call, in workstreams.CheckpointWrite) (workstreams.Checkpoint, error) {
	owner := call.Tenant()
	id := stableDocumentID("checkpoint", owner, in.WorkstreamID, in.RuntimeID)
	parent, err := docstore.Doc("users", owner, workstreamCollection, in.WorkstreamID)
	if err != nil {
		return workstreams.Checkpoint{}, err
	}
	ref, err := docstore.Doc("users", owner, workstreamCollection, in.WorkstreamID, checkpointCollection, id)
	if err != nil {
		return workstreams.Checkpoint{}, err
	}
	hash, err := checkpointHash(in.CheckpointProposal)
	if err != nil {
		return workstreams.Checkpoint{}, err
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	base := workstreams.Checkpoint{CheckpointProposal: in.CheckpointProposal, ID: id, WorkstreamID: in.WorkstreamID, UpdatedAt: now}
	var result workstreams.Checkpoint
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		receipt, replay, mutationErr := beginMutation[workstreams.Checkpoint](tx, owner, in.Mutation, "checkpoint-upsert:"+in.WorkstreamID+":"+in.RuntimeID, hash)
		if mutationErr != nil {
			return mutationErr
		}
		if replay != nil {
			normalizeCheckpoint(replay)
			if !replay.Valid() {
				return errors.New("invalid stored checkpoint receipt")
			}
			result = *replay
			return nil
		}
		result, mutationErr = saveCheckpoint(tx, parent, ref, in.Generation, base, hash)
		if mutationErr != nil {
			return mutationErr
		}
		return finishMutation(tx, receipt, hash, result, now)
	})
	return result, err
}

func saveCheckpoint(tx *docstore.Tx, parent, ref docstore.Ref, generation int64, base workstreams.Checkpoint, hash string) (workstreams.Checkpoint, error) {
	latest, err := parentSequence(tx, parent, generation)
	if err != nil {
		return workstreams.Checkpoint{}, err
	}
	if base.Sequence > latest {
		return workstreams.Checkpoint{}, workstreams.ErrWorkflowConflict
	}
	var existing workstreams.Checkpoint
	found, err := tx.Get(ref, &existing)
	if err != nil {
		return workstreams.Checkpoint{}, err
	}
	if found {
		normalizeCheckpoint(&existing)
		switch {
		case !existing.Valid():
			return workstreams.Checkpoint{}, errors.New("invalid stored checkpoint")
		case existing.Sequence > base.Sequence:
			return workstreams.Checkpoint{}, workstreams.ErrWorkflowConflict
		case existing.Sequence == base.Sequence:
			prior, err := checkpointHash(existing.CheckpointProposal)
			if err != nil {
				return workstreams.Checkpoint{}, err
			}
			if prior != hash {
				return workstreams.Checkpoint{}, workstreams.ErrWorkflowConflict
			}
			return existing, nil
		}
	}
	return base, tx.Set(ref, base)
}

func checkpointHash(p workstreams.CheckpointProposal) (string, error) {
	return mutationHash(map[string]any{"runtime_id": p.RuntimeID, "context_summary": p.Context, "last_event_sequence": p.Sequence, "evidence_refs": evidenceHashFields(p.Evidence)})
}

func evidenceHashFields(refs []workstreams.EvidenceRef) []map[string]any {
	evidence := make([]map[string]any, 0, len(refs))
	for _, e := range refs {
		evidence = append(evidence, map[string]any{
			"id": e.ID, "kind": e.Kind, "scope": e.Scope, "device_id": e.DeviceID, "version": e.Version,
			"excerpt_hash": e.ExcerptHash, "transcript_segment_ids": e.SegmentIDs,
			"start_seconds": pythonFloat(e.Start), "end_seconds": pythonFloat(e.End),
		})
	}
	return evidence
}

func pythonFloat(value *float64) any {
	if value == nil {
		return nil
	}
	f := *value
	if f != 0 && (f < 0.0001 || f >= 1e16) {
		return json.Number(strconv.FormatFloat(f, 'e', -1, 64))
	}
	text := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(text, ".") {
		text += ".0"
	}
	return json.Number(text)
}

// ListCheckpoints reads the runtime checkpoints in stored document order.
func (s *Store) ListCheckpoints(ctx context.Context, call apix.Call, id string) ([]workstreams.Checkpoint, error) {
	var checkpoints []workstreams.Checkpoint
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		checkpoints, err = listCheckpoints(tx, id)
		return err
	})
	return checkpoints, err
}

func listCheckpoints(tx docstore.TenantReadTx, id string) ([]workstreams.Checkpoint, error) {
	var checkpoints = []workstreams.Checkpoint{}
	scan := docstore.GroupScan{
		Collection: checkpointCollection, Limit: 500,
		// Projecting known fields would hide extras forbidden by ContinuationCheckpoint.
		FullDocument: true,
	}
	for {
		rows, scanErr := tx.ScanChildren([]string{workstreamCollection, id}, scan)
		if scanErr != nil {
			return nil, scanErr
		}
		for _, row := range rows {
			checkpoint, ok := decodeCheckpointRow(row.Fields)
			if ok {
				checkpoints = append(checkpoints, checkpoint)
			}
		}
		if len(rows) < scan.Limit {
			return checkpoints, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

func decodeCheckpointRow(fields map[string]any) (workstreams.Checkpoint, bool) {
	raw, err := json.Marshal(fields)
	if err != nil {
		return workstreams.Checkpoint{}, false
	}
	var checkpoint workstreams.Checkpoint
	normalizeCheckpoint(&checkpoint)
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&checkpoint); err != nil || !checkpoint.Valid() {
		return workstreams.Checkpoint{}, false
	}
	return checkpoint, true
}

func normalizeCheckpoint(checkpoint *workstreams.Checkpoint) {
	if checkpoint.Evidence == nil {
		checkpoint.Evidence = []workstreams.EvidenceRef{}
	}
}

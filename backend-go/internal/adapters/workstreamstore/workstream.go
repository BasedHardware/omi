package workstreamstore

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PatchWorkstream applies an explicit field update and stores the complete response receipt.
func (s *Store) PatchWorkstream(ctx context.Context, call apix.Call, in workstreams.WorkstreamPatch) (workstreams.Workstream, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, workstreamCollection, in.WorkstreamID)
	if err != nil {
		return workstreams.Workstream{}, err
	}
	hash, err := mutationHash(in.HashFields)
	if err != nil {
		return workstreams.Workstream{}, err
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	patch := maps.Clone(in.Fields)
	patch["updated_at"] = now
	var result workstreams.Workstream
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		receipt, replay, mutationErr := beginMutation[workstreams.Workstream](tx, owner, in.Mutation, "workstream-update:"+in.WorkstreamID, hash)
		if mutationErr != nil {
			return mutationErr
		}
		if replay != nil {
			if !replay.Valid() {
				return errors.New("invalid stored workstream receipt")
			}
			result = *replay
			return nil
		}
		result, mutationErr = patchWorkstream(tx, ref, in.Generation, patch)
		if mutationErr != nil {
			return mutationErr
		}
		return finishMutation(tx, receipt, hash, result, now)
	})
	return result, err
}

func patchWorkstream(tx *docstore.Tx, ref docstore.Ref, generation int64, patch map[string]any) (workstreams.Workstream, error) {
	var fields map[string]any
	found, err := tx.Get(ref, &fields)
	if err != nil {
		return workstreams.Workstream{}, err
	}
	if !found {
		return workstreams.Workstream{}, workstreams.ErrWorkflowMissing
	}
	stored, ok := fields["account_generation"].(int64)
	if !ok && fields["account_generation"] != nil {
		return workstreams.Workstream{}, errors.New("invalid stored account generation")
	}
	if stored != generation {
		return workstreams.Workstream{}, workstreams.ErrWorkflowConflict
	}
	delete(fields, "account_generation")
	if _, decodeErr := decodeWorkstream(fields); decodeErr != nil {
		return workstreams.Workstream{}, decodeErr
	}
	maps.Copy(fields, patch)
	result, err := decodeWorkstream(fields)
	if err != nil {
		return workstreams.Workstream{}, err
	}
	return result, tx.Update(ref, patch)
}

func decodeWorkstream(fields map[string]any) (workstreams.Workstream, error) {
	raw, err := json.Marshal(fields)
	if err != nil {
		return workstreams.Workstream{}, err
	}
	var row workstreams.Workstream
	if err := json.Unmarshal(raw, &row); err != nil || !row.Valid() {
		return workstreams.Workstream{}, errors.New("invalid stored workstream")
	}
	return row, nil
}

// readWorkstream omits a stored row that cannot be parsed by the public schema.
func readWorkstream(tx docstore.TenantReadTx, id string) (workstreams.Workstream, error) {
	var result workstreams.Workstream
	var row map[string]any
	found, err := tx.Get([]string{workstreamCollection, id}, &row)
	if err != nil {
		return result, err
	}
	if !found {
		return result, workstreams.ErrWorkflowMissing
	}
	return storedWorkstream(row)
}

func storedWorkstream(row map[string]any) (workstreams.Workstream, error) {
	var result workstreams.Workstream
	delete(row, "account_generation")
	for k := range row {
		switch k {
		case "workstream_id", "goal_id", "title", "objective", "status", "current_state_summary", "next_review_at", "last_meaningful_progress_at", "latest_event_sequence", "created_at", "updated_at":
		default:
			return result, workstreams.ErrWorkflowMissing
		}
	}
	result, err := decodeWorkstream(row)
	if err != nil {
		return result, workstreams.ErrWorkflowMissing
	}
	return result, nil
}

// Detail reads all related collections under the same deletion fence.
func (s *Store) Detail(tasks func(docstore.TenantReadTx, string) ([]map[string]any, error)) func(context.Context, apix.Call, string) (workstreams.Detail, error) {
	return func(ctx context.Context, c apix.Call, id string) (workstreams.Detail, error) {
		var d workstreams.Detail
		err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			var err error
			if d.Workstream, err = readWorkstream(tx, id); err != nil {
				return err
			}
			if d.Tasks, err = tasks(tx, id); err != nil {
				return err
			}
			page := workstreams.EventPage{WorkstreamID: id, After: max(0, d.Workstream.Sequence-100), Limit: 100}
			if d.Events, err = listEvents(tx, page); err != nil {
				return err
			}
			if d.Artifacts, err = listArtifacts(tx, workstreams.ArtifactPage{WorkstreamID: id, Limit: 100}); err != nil {
				return err
			}
			d.Checkpoints, err = listCheckpoints(tx, id)
			return err
		})
		return d, err
	}
}

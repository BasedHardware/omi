package taskintegrationsstore

import (
	"context"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Intervene registers a future intervention or returns the same immutable receipt.
func (s *Store) Intervene(ctx context.Context, call apix.Call, input taskintegrations.Mutation) (taskintegrations.Document, error) {
	return fenced(ctx, call, s.docs, false, func(o ownerTx) (taskintegrations.Document, error) {
		if err := o.requireGeneration(input.Generation); err != nil {
			return nil, err
		}
		if !taskintegrations.Time(input.Body, "expires_at").After(input.Now) {
			return nil, taskintegrations.ErrInvalidWindow
		}
		generation := genText(input.Generation)
		id := taskintegrations.StableID("intervention", o.uid, generation, taskintegrations.String(input.Body, "surface"), string(input.Key))
		record := maps.Clone(input.Body)
		record["intervention_id"] = id
		record["attribution_chain_id"] = taskintegrations.StableID("attr", o.uid, generation, id)
		record["created_at"] = input.Now
		return o.createOrReplay(interventions, id, taskintegrations.InterventionRecord, input, record)
	})
}

// Outcome records a result only if the originating chain authorizes its subject.
func (s *Store) Outcome(ctx context.Context, call apix.Call, input taskintegrations.Mutation) (taskintegrations.Document, error) {
	return fenced(ctx, call, s.docs, false, func(o ownerTx) (taskintegrations.Document, error) {
		if err := o.requireGeneration(input.Generation); err != nil {
			return nil, err
		}
		if err := s.authorizeOutcome(o, input); err != nil {
			return nil, err
		}
		id := taskintegrations.StableID("outcome", o.uid, genText(input.Generation), string(input.Key))
		record := maps.Clone(input.Body)
		record["outcome_id"], record["occurred_at"] = id, input.Now
		return o.createOrReplay(outcomes, id, taskintegrations.OutcomeRecord, input, record)
	})
}

func (o ownerTx) createOrReplay(collection, id string, contract taskintegrations.Contract, input taskintegrations.Mutation, record taskintegrations.Document) (taskintegrations.Document, error) {
	ref, err := o.doc(collection, id)
	if err != nil {
		return nil, err
	}
	row, err := get(o.tx, ref)
	if err != nil {
		return nil, err
	}
	hash := taskintegrations.RequestHash(input.Body)
	if row != nil {
		if row["_request_hash"] != hash {
			return nil, taskintegrations.ErrConflict
		}
		return storedModel(contract, row)
	}
	payload := maps.Clone(record)
	payload["_request_hash"], payload["account_generation"] = hash, input.Generation
	return record, o.tx.Set(ref, payload)
}

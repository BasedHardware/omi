package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/httpunit"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

var _ unitFactory = mountTaskintegrations

func mountTaskintegrations(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	// The parity corpus seeds peer read fixtures. Candidate writes are exercised
	// against the owning port contract in the Slice 1 adapter tests.
	store := taskintegrationsstore.New(k.Docs, taskIntegrationFixtures{}, nil, k.Log)
	unit := httpunit.Unit(store, k.Clock, func(platform, hash string) string {
		return (pilot.Device{Platform: platform, Hash: hash}).ClientDeviceID()
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}

type taskIntegrationFixtures struct{}

func (taskIntegrationFixtures) Candidate(tx *docstore.Tx, uid, id string) (taskintegrationsstore.CandidateResult, error) {
	row, err := taskIntegrationFixture(tx, uid, "candidates", id)
	return taskintegrationsstore.CandidateResult{
		TaskID: taskintegrations.String(row, "result_task_id"), WorkstreamID: taskintegrations.String(row, "result_workstream_id"),
	}, err
}

func (taskIntegrationFixtures) TaskWorkstream(tx *docstore.Tx, uid, id string) (string, error) {
	row, err := taskIntegrationFixture(tx, uid, "action_items", id)
	return taskintegrations.String(row, "workstream_id"), err
}

func (taskIntegrationFixtures) ArtifactExists(tx *docstore.Tx, uid, workstream, artifact string) (bool, error) {
	row, err := taskIntegrationFixture(tx, uid, "workstreams", workstream, "artifact_refs", artifact)
	return row != nil, err
}

func (taskIntegrationFixtures) OpenWorkstream(tx *docstore.Tx, uid, id string, generation int64) (bool, error) {
	row, err := taskIntegrationFixture(tx, uid, "workstreams", id)
	stored := row["account_generation"]
	if _, present := row["account_generation"]; !present {
		stored = int64(0)
	}
	return row["status"] == "open" && stored == generation, err
}

func taskIntegrationFixture(tx *docstore.Tx, uid string, path ...string) (map[string]any, error) {
	ref, err := docstore.Doc("users", uid, path...)
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	exists, err := tx.Get(ref, &fields)
	if !exists || err != nil {
		return nil, err
	}
	if fields == nil {
		fields = map[string]any{}
	}
	return fields, nil
}

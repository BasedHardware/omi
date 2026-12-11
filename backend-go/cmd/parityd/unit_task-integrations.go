package main

import (
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/httpunit"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

var _ unitFactory = mountTaskintegrations

func mountTaskintegrations(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	completions := taskCompletionFixtures{candidates: stagedtaskstore.New(k.Docs)}
	store := taskintegrationsstore.New(k.Docs, taskintegrationsstore.StagingSubjects{}, completions, k.Log)
	unit := httpunit.Unit(store, k.Clock, func(platform, hash string) string {
		return (pilot.Device{Platform: platform, Hash: hash}).ClientDeviceID()
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}

// taskCompletionFixtures replays a Candidate already committed before a feedback link failed.
type taskCompletionFixtures struct {
	candidates *stagedtaskstore.Store
}

func (taskCompletionFixtures) RejectPending(context.Context, apix.Call, string, string, int64) error {
	return taskintegrationsstore.ErrPeerUnavailable
}

func (f taskCompletionFixtures) CompleteTask(ctx context.Context, call apix.Call, task, feedback string, generation int64) (string, error) {
	id := taskintegrations.StableID("cand", call.Tenant(), strconv.FormatInt(generation, 10), "already-handled:"+feedback)
	candidate, err := f.candidates.Candidate(ctx, call, id)
	if err != nil {
		return "", err
	}
	if candidate["candidate_id"] != id || candidate["task_id"] != task ||
		candidate["proposed_action"] != "complete" || candidate["account_generation"] != generation {
		return "", taskintegrationsstore.ErrPeerUnavailable
	}
	return id, nil
}

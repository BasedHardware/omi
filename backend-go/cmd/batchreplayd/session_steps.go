package main

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (r *sessionReplay) step(ctx context.Context, step batchstub.Step) error {
	if err := r.Advance(step); err != nil {
		return err
	}
	if r.Elapsed() != r.lastElapsed {
		if err := r.advanceRetries(ctx); err != nil {
			return err
		}
		r.lastElapsed = r.Elapsed()
	}
	switch step.Do {
	case "upload":
		if err := r.admit(ctx, step.Upload); err != nil {
			return err
		}
		return r.publish(ctx, time.Now())
	case "drain":
		return r.drainCompute(ctx)
	case "advance":
		return r.expireClaims(ctx)
	case "pump":
		_, err := r.claimStep(ctx, step.Who, r.paused[step.Who])
		return err
	case "pause":
		r.paused[step.Who] = true
		return nil
	case "resume":
		delete(r.paused, step.Who)
		if claim, found := r.claims[step.Who]; found {
			delete(r.claims, step.Who)
			return r.startCompute(ctx, claim.lease)
		}
		return nil
	case "lease":
		ok, err := r.claimStep(ctx, step.Who, true)
		if err == nil && !ok {
			return errors.New("fixture could not acquire a session reservation")
		}
		return err
	case "heartbeat", "complete", "fail":
		return r.reportClaim(ctx, step)
	case "privacy":
		return r.privacyStep(ctx, step)
	case "entitlement":
		uid := r.Owners()[step.Owner]
		r.ObserveFunding(step.Owner, step.Generation, step.Exhausted)
		return r.base.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
			return scope.ObserveEntitlement(ctx, queue.EntitlementSnapshot{Generation: step.Generation, Exhausted: step.Exhausted})
		})
	case "fault":
		r.publishFault = step.At
		return nil
	case "crash":
		r.crash = step.At
		return nil
	case "checkpoint", "poll":
		// Intermediate poll/status belongs to the decision-stream mode.
		return nil
	default:
		return fmt.Errorf("unsupported session replay step: %s", step.Do)
	}
}

func (r *sessionReplay) drainCompute(ctx context.Context) error {
	for range 1024 {
		leases, err := r.pull(ctx, 8)
		if err != nil {
			return err
		}
		if len(leases) == 0 {
			return r.settleDue(ctx)
		}
		for _, lease := range leases {
			if err := r.startCompute(ctx, lease); err != nil {
				return err
			}
		}
	}
	return errors.New("session compute did not reach idle")
}

func (r *sessionReplay) finish(ctx context.Context) error {
	if err := r.drainCompute(ctx); err != nil {
		return err
	}
	// Store revisions use the database clock. Cross the debounce window
	// relative to that clock after issuing the script's last compute result.
	return r.publish(ctx, time.Now().Add(time.Minute))
}

func (r *sessionReplay) privacyStep(ctx context.Context, step batchstub.Step) error {
	switch step.Op {
	case "purge":
		uid := r.Owners()[step.Owner]
		if uid == "" {
			return errors.New("missing replay owner to erase")
		}
		if err := r.base.queue.Erase(ctx, uid, func() error { return nil }); err != nil {
			return err
		}
		r.erased[uid] = true
		return nil
	case "delete_conversation":
		upload := r.uploads[step.Upload]
		ref, err := docstore.Doc("users", upload.input.Owner, "conversations", upload.input.Target)
		if err != nil {
			return err
		}
		err = r.base.queue.Tenant(ctx, upload.input.Owner, func(scope *queue.Scope) error {
			return r.base.observer.Fenced(ctx, scope.Admitting(), upload.input.Owner, func(tx *docstore.Tx) error {
				return tx.Delete(ref)
			})
		})
		if err != nil {
			return err
		}
		if err := r.privacy.EnqueueConversation(ctx, upload.input.Owner, upload.input.Target); err != nil {
			return err
		}
		// A replay owner never has a legal hold.
		erase := sessionprivacy.Eraser{
			Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
				return false, func(context.Context) error { return nil }, nil
			},
			Remove: func(_ context.Context, uid, key string) error {
				delete(r.objects, "replay://"+uid+"/"+key)
				return nil
			},
		}
		for range 2 {
			if _, err := r.privacy.Purge(ctx, erase); err != nil {
				return err
			}
		}
		return nil
	default:
		return fmt.Errorf("unsupported session replay privacy step: %s", step.Op)
	}
}

package stagedtasks

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Promotion owns the versioned empty projection and the selected task's decision.
type Promotion interface {
	Promote(context.Context, apix.Call) (Document, error)
}

// TopID uses the same complete projection as GET, before pagination.
func TopID(legacy, candidates []Document) string {
	items := projection(legacy, candidates)
	if len(items) == 0 {
		return ""
	}
	return text(items[0]["id"])
}

// ErrNoTask denotes a successful poll of an empty projection.
var ErrNoTask = errors.New("no staged tasks available")

// PromotionUnit registers the released poll independently of the read unit.
func PromotionUnit(store Promotion) apix.Unit {
	promote := route(apix.EffectMutation, "POST", "/v1/staged-tasks/promote", apix.BodyNone,
		func(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
			task, err := store.Promote(ctx, call)
			if errors.Is(err, ErrNoTask) {
				return apix.Output{Body: Document{"promoted": false, "reason": "No staged tasks available", "promoted_task": nil}}, nil
			}
			if err != nil {
				return apix.Output{}, err
			}
			return apix.Output{Body: Document{"promoted": true, "reason": nil, "promoted_task": task}}, nil
		})
	promote.Policy.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: "staged-promote", Routes: []apix.Route{promote}, Reasons: []apix.Reason{"promotion_failed", "task_scan_limit", "deletion_check_failed"}}
}

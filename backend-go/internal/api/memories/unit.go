// Package memories serves the mixed memory list, ledger history and review detail.
package memories

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const reasonMissing apix.Reason = "review_missing"

// ErrReviewNotFound reports an absent review item.
var ErrReviewNotFound = errors.New("review item not found")

// Reasons lists the unit's custom request outcomes.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonMissing, HistoryFailure, ReviewUnavailable}
}

// ReviewReader reads the caller's review item and checks canonical source authority.
type ReviewReader interface {
	ReviewDetail(context.Context, apix.Call, string) (map[string]any, error)
}

// Unit returns the review-detail API declaration.
func Unit(store ReviewReader) apix.Unit {
	return apix.Unit{
		Name: "memories", Reasons: Reasons(),
		Routes: []apix.Route{{
			Method: "GET", Pattern: "/v3/memories/review-queue/{review_id}",
			Policy: apix.Policy{
				Effect:   apix.EffectPureRead,
				Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
				Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
				RateLimit: apix.RateLimit{Name: "memories:review", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow},
				Surface:   apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories,
			},
			Handle: apix.Typed(
				func(in apix.Input) (string, *apix.Error) { return in.Path("review_id"), nil },
				func(ctx context.Context, call apix.Call, id string) (map[string]any, error) {
					item, err := store.ReviewDetail(ctx, call, id)
					if errors.Is(err, ErrReviewNotFound) {
						err = &apix.Error{Status: 404, Reason: reasonMissing, Detail: "Review item not found"}
					}
					return item, err
				},
				func(item map[string]any) apix.Output { return apix.Output{Body: item} },
			),
		}},
	}
}

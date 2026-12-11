package main

import (
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apiratelimit"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountReview(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	// Same synthetic key as backend/testing/e2e/conftest.py.
	store := reviewstore.New(k.Docs, k.Clock, "test-encryption-secret-for-e2e-testing-32chars!", nil)
	return k.Serve(review.Unit(store, true, true), apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}

// MountReviewChanges is an opt-in local recorder mount. The registered Review
// unit and its pinned corpus continue to exercise Slice A.
func MountReviewChanges(k *Kit, directory, cell *pgxpool.Pool, audience reviewstore.DreamAudience, reviewOn, spacesOn bool) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	changes := reviewstore.NewChanges(k.Docs, k.Clock, "test-encryption-secret-for-e2e-testing-32chars!", audience)
	spaces := reviewstore.NewSpaces(directory, cell, k.Clock)
	limiter, err := apiratelimit.New(k.Redis, apiratelimit.Config{Boost: 1})
	if err != nil {
		return Mount{}, err
	}
	return k.Serve(review.ChangesUnit(changes, spaces, reviewOn, spacesOn), apitest.Deps{Gate: gate, Limiter: limiter}), nil
}

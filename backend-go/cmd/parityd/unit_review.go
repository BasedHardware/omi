package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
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

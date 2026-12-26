package main

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// settleRefusal turns an owner refusal into a retryable one only when the authority shows nothing
// lasting against the owner. The upload stays refused either way.
func (s sessionHTTP) settleRefusal(ctx context.Context, uid string, err error) error {
	if s.ownerPending == nil || !errors.Is(err, session.ErrOwnerRefused) {
		return err
	}
	if pending, readErr := s.ownerPending(ctx, uid); readErr != nil || !pending {
		return err
	}
	return session.ErrPrivacyPending
}

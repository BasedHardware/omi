// Package batchconv encodes and publishes session conversations.
package batchconv

import (
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

var (
	// ErrPrivacy indicates that the owner's protection level prevents publication.
	ErrPrivacy = errors.New("batchconv: privacy authority refused assignment")
	// ErrPlan indicates an invalid speech result for publication.
	ErrPlan = errors.New("batchconv: invalid speech result")
)

type encoder struct {
	now                time.Time
	summaryLane, owner string
	codec              crypt.Codec
	// sidecarsPerPart leaves the speaker sidecar limit to transcriptparts.Prepare, which
	// applies it to each part as Python does.
	sidecarsPerPart bool
}

func value[T any](row map[string]any, key string) T {
	if result, ok := row[key].(T); ok {
		return result
	}
	var zero T
	return zero
}

func asMap(raw any) map[string]any {
	if row, ok := raw.(map[string]any); ok {
		return row
	}
	return nil
}

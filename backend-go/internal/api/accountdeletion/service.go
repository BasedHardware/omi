// Package accountdeletion implements the dark grace, erasure and portability unit.
package accountdeletion

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// RefusalError separates ineligible jobs from retryable infrastructure failures.
type RefusalError string

func (e RefusalError) Error() string { return string(e) }

// Reasons for refusing a transition.
const (
	ErrInactive  RefusalError = "inactive deletion request"
	ErrEarly     RefusalError = "grace period has not elapsed"
	ErrExpired   RefusalError = "restore window closed"
	ErrCompleted RefusalError = "wipe already completed"
	ErrBusy      RefusalError = "wipe lease unavailable"
	ErrHeld      RefusalError = "legal hold or invalid authority"
	// ErrDeadLettered is terminal for this unit: the job used every attempt.
	ErrDeadLettered RefusalError = "wipe attempts exhausted"
)

// Admission combines route flags with the configured grace window.
type Admission struct {
	Grace, EraseNow bool
	WindowDays      int
}

// Schedule identifies one durable request and its restore deadline.
type Schedule struct {
	Job string
	Due time.Time
}

// Claim binds each destructive operation to a single worker attempt.
type Claim struct{ Owner, Job, Token string }

// Store owns the marker, gate, lease and bounded deletion transactions.
type Store interface {
	Request(context.Context, apix.Call, Admission) (Schedule, error)
	Cancel(context.Context, apix.Call, string) error
	Claim(context.Context, apix.Call, string) (Claim, error)
	Apply(context.Context, apix.Call, Claim, Target, Effects) error
	Finish(context.Context, apix.Call, Claim, bool) error
}

// Effects must erase the data of Claim.Owner idempotently by job and target.
// A nil result certifies completion, including required provider verification.
type Effects interface {
	Erase(context.Context, apix.Call, Claim, string) error
}

// Service is never mounted. A worker must supply the job from the durable schedule.
type Service struct {
	Store
	Effects Effects
}

// Wipe is separate from admission. A failed step leaves the owner fenced.
func (s Service) Wipe(ctx context.Context, c apix.Call, job string) error {
	if s.Effects == nil {
		return errors.New("missing erasure provider")
	}
	claim, err := s.Claim(ctx, c, job)
	if err != nil {
		return err
	}
	for _, target := range Inventory() {
		if target.Kind == "child" || target.Kind == "retained" {
			continue
		}
		if err = s.Apply(ctx, c, claim, target, s.Effects); err != nil {
			return errors.Join(err, s.Finish(ctx, c, claim, false))
		}
	}
	return s.Finish(ctx, c, claim, true)
}

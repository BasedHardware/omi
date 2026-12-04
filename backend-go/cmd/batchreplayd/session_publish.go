package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (r *sessionReplay) publish(ctx context.Context, now time.Time) error {
	writer := batchconv.SessionWriter{Docs: r.base.docs, Clock: clock.System{}}
	for range 1024 {
		targets, err := r.store.PublicationTargets(ctx, now, 100)
		if err != nil || len(targets) == 0 {
			return err
		}
		for _, target := range targets {
			err := r.base.queue.Tenant(ctx, target.UID, func(scope *queue.Scope) error {
				return scope.Subject(ctx, "session.publish", target.ID, func() error {
					return r.store.Publish(ctx, scope.Admitting(), target.ID, now, writer)
				})
			})
			if err != nil {
				return err
			}
		}
	}
	return errors.New("session flusher did not reach idle")
}

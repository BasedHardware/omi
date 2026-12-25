package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (r *sessionReplay) publish(ctx context.Context, now time.Time) error {
	writer := replaySessionWriter{
		Docs: r.base.docs, Clock: clock.System{},
		fault: &r.publishFault,
	}
	for range 1024 {
		targets, err := r.privacy.PublicationTargets(ctx, now, 100)
		if err != nil || len(targets) == 0 {
			return err
		}
		for _, target := range targets {
			err := r.publishTarget(ctx, target, now, writer)
			if err != nil && !errors.Is(err, errReplayPublication) {
				return err
			}
		}
	}
	return errors.New("session flusher did not reach idle")
}

func (r *sessionReplay) publishTarget(ctx context.Context, target sessionprivacy.PublicationTarget, now time.Time, writer replaySessionWriter) error {
	return r.base.queue.Tenant(ctx, target.UID, func(scope *queue.Scope) error {
		return scope.Subject(ctx, "session.publish", target.ID, func() error {
			refused, err := r.privacy.PublicationRefused(ctx, target.UID, target.ID)
			if err != nil || refused {
				return err
			}
			return r.store.Publish(ctx, scope.Admitting(), target.ID, now, writer)
		})
	})
}

var errReplayPublication = errors.New("synthetic failure during publication")

type replaySessionWriter struct {
	batchconv.SessionWriter
	fault *string
}

func (w replaySessionWriter) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	if *w.fault != "" {
		*w.fault = ""
		return errReplayPublication
	}
	return w.SessionWriter.Flush(ctx, a, row, chunks)
}

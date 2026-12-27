package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Enable only after all readers, including rollback builds, understand the notice.
func unavailableCopies(cfg sessionConfig, objects batchobjects.SessionObjects) sessionstore.CopyLookup {
	if !cfg.finishUnavailable {
		return nil
	}
	return batchobjects.FinishCopies{SessionObjects: objects}
}

func (s *sessionRuntime) repairRecording(ctx context.Context, a queue.Admitting, target sessionstore.PublicationTarget) (err error) {
	id, err := s.store.RepairFinish(ctx, a, target.ID, s.records.writer)
	if err != nil || id == "" || s.finishCopies == nil || s.purger.gate == nil {
		return err
	}
	held, release, err := s.purger.gate(ctx, target.UID)
	if errors.Is(err, docstore.ErrEraseGateBusy) {
		return queue.ErrDeferred
	}
	if err != nil || held {
		return err
	}
	defer func() {
		cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
		err = errors.Join(err, release(cleanup))
	}()
	t := sessionstore.FinishTarget{UID: target.UID, ID: target.ID, Conversation: id}
	_, err = s.store.ReportUnavailable(ctx, a, t, time.Now().UTC(), s.records.writer, s.finishCopies)
	return err
}

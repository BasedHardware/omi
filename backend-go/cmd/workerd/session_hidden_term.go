package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// keepHiddenSound counts what it did with the copies: one that is lost was gone before its time. Then it ends the
// wait of words that nobody asked for.
func (s *sessionRuntime) keepHiddenSound(ctx context.Context) error {
	renewed, lost, err := s.store.KeepHiddenSound(ctx)
	s.steps.WithLabelValues("hidden_sound", "ok").Add(float64(renewed))
	s.steps.WithLabelValues("hidden_sound", "lost").Add(float64(lost))
	eraser := s.purger.eraser()
	eraser.Opened, eraser.Show = s.hiddenOpened, s.showHidden
	ended, endErr := s.privacy.EndHidden(ctx, eraser)
	s.steps.WithLabelValues("hidden_sound", "ended").Add(float64(ended))
	if err = errors.Join(err, endErr); err != nil {
		s.steps.WithLabelValues("hidden_sound", "error").Inc()
	}
	return err
}

// hiddenOpened reports that a deletion mark says that its late sound may be shown, or is gone.
func (s *sessionRuntime) hiddenOpened(ctx context.Context, words sessionprivacy.HiddenWords) (opened bool, err error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	err = s.gpu.queue.Tenant(ctx, words.UID, func(sc *queue.Scope) (openErr error) {
		opened, openErr = s.writer.Opened(ctx, sc.Admitting(), words.UID, words.Deletions)
		return openErr
	})
	if errors.Is(err, queue.ErrErased) {
		return false, docstore.ErrOwnerDeleting
	}
	return opened && err == nil, err
}

// showHidden does the second half of the operator's command, in case it was not done.
func (s *sessionRuntime) showHidden(ctx context.Context, words sessionprivacy.HiddenWords) error {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	_, err := s.store.ShowHidden(ctx, words.UID, words.First, words.Last)
	return err
}

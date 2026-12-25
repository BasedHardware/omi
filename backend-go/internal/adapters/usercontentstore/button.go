package usercontentstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type buttonKey struct {
	owner, device string
}

type buttonLock struct {
	ready chan struct{}
	users int
}

// ButtonEvent serializes gestures per owner and device before checking the
// marker and opt-in settings. Developer delivery failures do not affect the ack.
func (s *SliceBStore) ButtonEvent(ctx context.Context, c apix.Call, event usercontent.ButtonEvent) error {
	release, err := s.lockButton(ctx, buttonKey{owner: c.Tenant(), device: event.DeviceID})
	if err != nil {
		return err
	}
	defer release()
	if admissionErr := s.webhookAdmission(ctx, c); admissionErr != nil {
		return admissionErr
	}
	owner := c.Tenant()
	const kind = usercontent.ButtonEventWebhook
	toggle, _, err := s.store.cache.Get(ctx, webhookToggleKey(owner, kind))
	if err != nil || toggle != "true" {
		return err
	}
	target, _, err := s.store.cache.Get(ctx, webhookURLKey(owner, kind))
	if err != nil || target == "" {
		return err
	}
	if s.cfg.Delivery == nil {
		return usercontent.ErrUnavailable
	}
	if err := c.Err(); err != nil {
		return err
	}
	// The delivery adapter owns attempt and outcome telemetry. Its result does not
	// change the receipt returned to the originating device.
	if deliveryErr := s.cfg.Delivery.DeliverButton(ctx, owner, target, event); deliveryErr != nil {
		return c.Err()
	}
	return nil
}

func (s *SliceBStore) lockButton(ctx context.Context, key buttonKey) (func(), error) {
	s.buttonMu.Lock()
	lock := s.buttons[key]
	if lock == nil {
		lock = &buttonLock{ready: make(chan struct{}, 1)}
		s.buttons[key] = lock
	}
	lock.users++
	s.buttonMu.Unlock()

	select {
	case lock.ready <- struct{}{}:
		return func() {
			<-lock.ready
			s.releaseButton(key, lock)
		}, nil
	case <-ctx.Done():
		s.releaseButton(key, lock)
		return nil, ctx.Err()
	}
}

func (s *SliceBStore) releaseButton(key buttonKey, lock *buttonLock) {
	s.buttonMu.Lock()
	defer s.buttonMu.Unlock()
	lock.users--
	if lock.users == 0 {
		delete(s.buttons, key)
	}
}

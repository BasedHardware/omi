package pushdfcm

import (
	"context"
	"errors"
)

// NotifyIfCurrent uses a per-call copy so simultaneous fan-outs cannot share a source check.
func (s *Sender) NotifyIfCurrent(ctx context.Context, uid, title, body string, current func(context.Context) bool) error {
	if current == nil {
		return errors.New("pushdfcm: source check required")
	}
	sender := *s
	sender.current = current
	return sender.Notify(ctx, uid, title, body)
}

// Notify is send_notification(uid, title, body) with no data. Like Python it reports only
// a token read failure. An unavailable owner, a failed send or a failed token cleanup is counted
// and swallowed.
func (s *Sender) Notify(ctx context.Context, uid, title, body string) error {
	outcome, err := s.notify(ctx, uid, title, body)
	s.obs.Notification(outcome)
	return err
}

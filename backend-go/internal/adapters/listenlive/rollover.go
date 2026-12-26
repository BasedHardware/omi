package listenlive

import (
	"context"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Rollover keeps the provider and checkpoint sample axis while creating a
// separate generation. Only the origin transaction can publish the successor.
func (r *Replay) Rollover(ctx context.Context, redis *redisx.Client, arm func(context.Context, Binding) error) (Binding, error) {
	c := r.browser
	if c == nil || c.device != "web" || c.archive != nil || c.originID != "" || c.prior != nil || c.audioAt.IsZero() || len(c.lines) != 0 || c.epochStart != 0 || r.Err() != nil {
		return Binding{}, ErrFenced
	}
	if err := r.browserWrite(ctx, func(*docstore.Tx, docstore.Ref, docstore.Ref) error { return nil }); err != nil {
		return Binding{}, err
	}
	next := *r
	next.b.Recording, next.b.Conversation, next.token = uuid.NewString(), uuid.NewString(), newID()
	next.browser = &browserCapture{device: c.device, originID: r.b.Recording, socket: c.socket, audioAt: c.audioAt, firstDuration: c.firstDuration, renewed: c.renewed}
	if err := next.createBrowser(ctx); err != nil {
		return Binding{}, err
	}
	if err := arm(ctx, next.b); err != nil {
		return Binding{}, err
	}
	if err := r.drainBrowser(ctx, "", &next); err != nil {
		return Binding{}, err
	}
	next.browser.linked = true
	*r = next
	return r.b, r.setPointer(ctx, redis)
}

func (r *Replay) link(tx *docstore.Tx, session docstore.Ref) error {
	b := r.b
	if err := r.privacy(tx); err != nil {
		return err
	}
	_, s, err := read(tx, "users", b.Owner, "recording_sessions", b.Recording)
	if err != nil {
		return err
	}
	_, d, err := read(tx, "users", b.Owner, "conversations", b.Conversation)
	if err != nil {
		return err
	}
	if s["uid"] != b.Owner || s["conversation_id"] != b.Conversation || s["updated_at"] != r.browser.leased || s["lifecycle_phase"] != "in_progress" || !r.matchesBrowser(d) {
		return ErrFenced
	}
	return tx.Update(session, row{"live_continuation": row{"conversation_id": b.Conversation, "recording_session_id": b.Recording}})
}

func (r *Replay) checkOrigin(tx *docstore.Tx) error {
	b := r.b
	_, s, err := read(tx, "users", b.Owner, "recording_sessions", r.browser.originID)
	if err != nil {
		return err
	}
	link, ok := s["live_continuation"].(row)
	if !ok || s["uid"] != b.Owner || link["conversation_id"] != b.Conversation || link["recording_session_id"] != b.Recording {
		return ErrFenced
	}
	return nil
}

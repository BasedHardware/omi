package convwritestore

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Wait subscribes before the first snapshot. The wake is a hint, and the final detail
// is a fresh read even when the initial row was ready.
func (s *Store) Wait(ctx context.Context, c apix.Call, id, until string) (string, json.RawMessage, error) {
	if s.Experiment == nil || !s.Experiment(ctx, c, "fast_end_feedback") {
		s.observeWait(until, "off")
		return "", nil, convwrite.ErrWaitOff
	}
	state, err := s.waitState(ctx, c, id, until)
	if err != nil {
		return "", nil, err
	}
	body, err := s.Detail(ctx, c, id)
	if err == nil {
		s.observeWait(until, state)
	}
	return state, body, err
}

func (s *Store) observeWait(until, state string) {
	if s.ObserveWait != nil {
		if until == "summary" && state == "outline" {
			state = "timeout"
		}
		s.ObserveWait(until, state)
	}
}

func (s *Store) waitState(ctx context.Context, c apix.Call, id, until string) (string, error) {
	deadline := s.Clock.Now().Add(20 * time.Second)
	var messages <-chan redisx.Message
	if sub := s.subscribe(ctx, c.Tenant()); sub != nil {
		defer sub.Close()
		messages = sub.Messages()
	}
	state, title, err := s.readState(ctx, c, id)
	checked := s.Clock.Now()
	for err == nil && state != "ready" && (until != "outline" || state != "outline") && checked.Before(deadline) {
		next := min(5*time.Second, deadline.Sub(checked))
		timer := s.Clock.After(next)
		if !wake(ctx, messages, id, timer) {
			if ctx.Err() != nil {
				return "", ctx.Err()
			}
			checked = checked.Add(next)
		}
		var current string
		state, current, err = s.readState(ctx, c, id)
		checked = later(checked, s.Clock.Now())
		if state == "outline" && current != "" && current != title {
			break
		}
	}
	return state, err
}

func later(a, b time.Time) time.Time {
	if b.After(a) {
		return b
	}
	return a
}

func (s *Store) subscribe(ctx context.Context, uid string) *redisx.Subscription {
	channel := "v3_summary_ready:" + uid
	switch s.Stage {
	case "prod":
	case "dev", "local", "offline":
		channel = s.Stage + ":" + channel
	default:
		return nil
	}
	sub, err := s.Redis.Subscribe(ctx, channel)
	if err != nil {
		return nil
	}
	return sub
}

func (s *Store) readState(ctx context.Context, c apix.Call, id string) (string, string, error) {
	uid := c.Tenant()
	var row map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		row, err = s.WaitRow(tx, uid, id)
		return err
	})
	if err != nil {
		return "", "", err
	}
	title := ""
	if structured, ok := row["structured"].(map[string]any); ok {
		if value, valid := structured["title"].(string); valid {
			title = value
		}
	}
	if truthy(row["v3_derived"]) {
		switch row["tile_state"] {
		case "done", "failed":
			return "ready", title, nil
		case "transcribing", "writing":
			return "outline", title, nil
		}
	} else if row["status"] == "completed" || row["status"] == "failed" {
		return "ready", title, nil
	}
	return "timeout", title, nil
}

// Other conversations share the channel and must not postpone the five-second reread.
func wake(ctx context.Context, messages <-chan redisx.Message, id string, timer <-chan time.Time) bool {
	for {
		select {
		case <-ctx.Done():
			return false
		case <-timer:
			return false
		case msg, ok := <-messages:
			if !ok {
				messages = nil
				continue
			}
			if msg.Payload == id {
				return true
			}
		}
	}
}

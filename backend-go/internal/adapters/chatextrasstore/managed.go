package chatextrasstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func chatFields(day, plan, exclusion string, at time.Time, bucket row) row {
	if plan == "" {
		plan = "_unattributed"
	}
	one := docstore.CounterDelta(int64(1))
	bucket["_metadata"] = row{"last_cost_status": "missing", "cost_status_counts": row{"missing": one}, "cost_exclusions": row{exclusion: one}}
	return row{"date": day, "last_updated": at, "plan_usage": row{plan: bucket}}
}

// Question uses the server execution id even when callers reuse a request id.
func (s *Store) Question(ctx context.Context, c apix.Call, execution string, platform *string, plan string) error {
	uid := c.Tenant()
	at := s.Clock.Now().UTC()
	day := at.Format(time.DateOnly)
	key := "desktop_chat_completions:" + execution
	id := fmt.Sprintf("%x", sha256.Sum256([]byte(uid+":"+key)))
	event, err := docstore.Doc("users", uid, "chat_quota_events", id)
	if err != nil {
		return err
	}
	usage, err := docstore.Doc("users", uid, "llm_usage", day)
	if err != nil {
		return err
	}
	data := row{"idempotency_key": key, "date": day, "created_at": at, "plan_id": plan, "plan_attribution_status": "complete", "source": "desktop_chat_completions", "platform": platform, "message_id": nil, "chat_session_id": nil}
	if plan == "" {
		data["plan_id"] = nil
		data["plan_attribution_status"] = "missing"
	}
	err = s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		one := docstore.CounterDelta(int64(1))
		daily := chatFields(day, plan, "chat_token_cost_not_recorded", at, row{"backend_chat": row{"call_count": one, "quota_questions": one}})
		daily["backend_chat"] = row{"quota_questions": one}
		if e := tx.Create(event, data); e != nil {
			return e
		}
		return tx.Merge(usage, daily)
	})
	if errors.Is(err, docstore.ErrExists) {
		return nil
	}
	return err
}

// Tokens records the provider report separately from the already counted question.
func (s *Store) Tokens(ctx context.Context, c apix.Call, u chatextras.ChatUsage) error {
	at := s.Clock.Now().UTC()
	day := at.Format(time.DateOnly)
	ref, err := docstore.Doc("users", c.Tenant(), "llm_usage", day)
	if err != nil {
		return err
	}
	totals, billed := row{}, row{}
	for key, n := range map[string]int64{"input_tokens": u.Input, "output_tokens": u.Output, "cache_read_tokens": u.Cached, "cache_write_tokens": 0, "total_tokens": u.Input + u.Output + u.Cached, "call_count": 1} {
		totals[key] = docstore.CounterDelta(n)
		if n != 0 {
			billed[key] = totals[key]
		}
	}
	daily := chatFields(day, u.Plan, "provider_token_cost_not_recorded", at, row{"desktop_chat": billed})
	daily["desktop_chat"], daily["desktop_chat_omi"] = totals, totals
	return s.DB.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Merge(ref, daily) })
}

package chatextrasstore

import (
	"context"
	"crypto/sha256"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// WebEnabled reads the account's web search setting from the data plane.
func (s *Store) WebEnabled(ctx context.Context, c apix.Call) bool {
	var user row
	if _, err := s.DB.ReadTenantRoot(ctx, c, []string{"assistant_settings"}, &user); err != nil {
		return false
	}
	settings, ok := user["assistant_settings"].(row)
	if !ok && user["assistant_settings"] != nil {
		return false
	}
	return value[row](settings["web_search"])["enabled"] != false
}

func chatPlan(usage row, plan, day, status, exclusion string, at time.Time) row {
	usage["date"] = day
	usage["last_updated"] = at
	if plan == "" {
		plan = "_unattributed"
	}
	bucket := child(child(usage, "plan_usage"), plan)
	meta := child(bucket, "_metadata")
	meta["last_cost_status"] = status
	add(child(meta, "cost_status_counts"), status, 1)
	add(child(meta, "cost_exclusions"), exclusion, 1)
	return bucket
}

// Question uses the server execution id even when callers reuse a request id.
func (s *Store) Question(ctx context.Context, c apix.Call, execution string, platform *string) error {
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
	plan := s.usagePlan(ctx, c)
	data := row{"idempotency_key": key, "date": day, "created_at": at, "plan_id": plan, "plan_attribution_status": "complete", "source": "desktop_chat_completions", "platform": platform, "message_id": nil, "chat_session_id": nil}
	if plan == "" {
		data["plan_id"] = nil
		data["plan_attribution_status"] = "missing"
	}
	return s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var prior row
		if exists, e := tx.Get(event, &prior); e != nil || exists {
			return e
		}
		daily := row{}
		if _, e := tx.Get(usage, &daily); e != nil {
			return e
		}
		bucket := chatPlan(daily, plan, day, "missing", "chat_token_cost_not_recorded", at)
		add(child(daily, "backend_chat"), "quota_questions", 1)
		add(child(bucket, "backend_chat"), "quota_questions", 1)
		add(child(bucket, "backend_chat"), "call_count", 1)
		if e := tx.Create(event, data); e != nil {
			return e
		}
		return tx.Set(usage, daily)
	})
}

// Tokens records the provider report separately from the already counted question.
func (s *Store) Tokens(ctx context.Context, c apix.Call, u chatextras.ChatUsage) error {
	at := s.Clock.Now().UTC()
	day := at.Format(time.DateOnly)
	ref, err := docstore.Doc("users", c.Tenant(), "llm_usage", day)
	if err != nil {
		return err
	}
	plan := s.usagePlan(ctx, c)
	return s.DB.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		daily := row{}
		if _, e := tx.Get(ref, &daily); e != nil {
			return e
		}
		status := "missing"
		if u.Searches != 0 {
			status = "partial"
		}
		bucket := chatPlan(daily, plan, day, status, "provider_token_cost_not_recorded", at)
		if u.Searches != 0 {
			for _, b := range []row{child(daily, "desktop_chat"), child(daily, "desktop_chat_omi"), child(bucket, "desktop_chat")} {
				b["cost_usd"] = number(b["cost_usd"]) + float64(u.Searches)*0.01
			}
		}
		for key, n := range map[string]int64{"input_tokens": u.Input, "output_tokens": u.Output, "cache_read_tokens": u.Cached, "cache_write_tokens": u.Written, "total_tokens": u.Input + u.Output + u.Cached + u.Written, "call_count": 1} {
			add(child(daily, "desktop_chat"), key, n)
			add(child(daily, "desktop_chat_omi"), key, n)
			if n != 0 {
				add(child(bucket, "desktop_chat"), key, n)
			}
		}
		return tx.Set(ref, daily)
	})
}

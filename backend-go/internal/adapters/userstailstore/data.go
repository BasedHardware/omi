package userstailstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Control returns nil only for an absent authoritative document.
func (s Store) Control(ctx context.Context, c apix.Call) (map[string]any, error) {
	r, err := docstore.Doc("users", c.Tenant(), "account_cutover", "state")
	if err != nil {
		return nil, err
	}
	var result doc
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var d doc
		exists, e := tx.Get(r, &d)
		result = nil
		if exists {
			result = d
		}
		return e
	})
	return result, err
}

// Choice checks the period on each transaction attempt, including idempotent replays.
func (s Store) Choice(ctx context.Context, c apix.Call, period string, proposal *userstail.Choice) (*userstail.Choice, error) {
	r, err := docstore.Doc("users", c.Tenant(), "budget_choice", "current")
	if err != nil {
		return nil, err
	}
	var out *userstail.Choice
	err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var d doc
		if _, e := tx.Get(r, &d); e != nil {
			return e
		}
		out = nil
		old := field[string](d, "period")
		value := field[string](d, "choice")
		if proposal != nil && (old > period || period != s.Clock.Now().UTC().Format("2006-01")) {
			return userstail.Refuse(409, "budget_period_changed")
		}
		if old == period && (value == "on_device" || value == "upgrade") {
			out = &userstail.Choice{Period: period, Value: value, DontAsk: d["dont_ask_again"] == true}
			if proposal != nil && *proposal != *out {
				return userstail.Refuse(409, "choice_already_recorded")
			}
			return nil
		}
		if proposal == nil {
			return nil
		}
		out = proposal
		return tx.Set(r, proposal)
	})
	return out, err
}

func child(d doc, key string) doc {
	v := field[doc](d, key)
	if v == nil {
		v = doc{}
		d[key] = v
	}
	return v
}

func inc(d doc, key string, n int64) { d[key] = field[int64](d, key) + n }

func addUsage(d doc, u userstail.Usage, plan bool) {
	for k, n := range map[string]int64{"input_tokens": u.Input, "output_tokens": u.Output, "cache_read_tokens": u.Read, "cache_write_tokens": u.Write, "total_tokens": u.Total, "call_count": 1} {
		if !plan || n != 0 {
			inc(d, k, n)
		}
	}
	if u.Cost != nil {
		d["cost_usd"] = field[float64](d, "cost_usd") + float64(field[int64](d, "cost_usd")) + *u.Cost
	}
}

// Usage increments all three views in one tenant transaction.
func (s Store) Usage(ctx context.Context, c apix.Call, u userstail.Usage) error {
	now := s.Clock.Now().UTC()
	today := now.Format(time.DateOnly)
	r, err := docstore.Doc("users", c.Tenant(), "llm_usage", today)
	if err != nil {
		return err
	}
	plan, err := s.Authority.Plan(ctx, c)
	if err != nil {
		return err
	}
	if plan == "" {
		plan = "_unattributed"
	}
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		d := doc{}
		if _, e := tx.Get(r, &d); e != nil {
			return e
		}
		d["date"], d["last_updated"] = today, now
		addUsage(child(d, "desktop_chat"), u, false)
		addUsage(child(d, "desktop_chat_"+u.Account), u, false)
		bucket := child(child(d, "plan_usage"), plan)
		addUsage(child(bucket, "desktop_chat"), u, true)
		meta := child(bucket, "_metadata")
		meta["last_cost_status"] = "missing"
		inc(child(meta, "cost_status_counts"), "missing", 1)
		inc(child(meta, "cost_exclusions"), "provider_cost_not_recorded", 1)
		return tx.Set(r, d)
	})
}

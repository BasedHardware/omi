package pipelinehttpstore

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
)

func expired(m row, now float64) bool {
	if number(as[row](m["first_week_summary"])["window_end_at"]) > now {
		return false
	}
	first := number(m["first_pending_at"])
	return first > 0 && first < now-72*3600
}

func keys(w work) (string, string) {
	switch w.Kind {
	case "provider_stt":
		return "task_token", "lease_token"
	case "batch_final_pass":
		return "token", "lease"
	default:
		return "task_token", "owner"
	}
}

func (s Store) outboxClaim(cl *claim, m row, now float64) row {
	w := cl.Work
	key, lease := keys(w)
	switch {
	case m[key] != w.Token || m["dormant"] == true || w.Kind == "provider_stt" && m["state"] != "open" || w.Kind == "batch_final_pass" && m["outcome"] != nil:
		cl.Stop, cl.Reason = "stale", "stale_token"
	case m[lease] == w.Lock:
		return row{lease: w.Lock} // The claim's commit landed and its reply was lost.
	case number(m["lease_until"]) > now:
		cl.Stop, cl.Reason = "busy", "lease_held"
	case lease == "owner" && expired(m, now):
		cl.Stop, cl.Reason = "deferred", "age_gate_72h"
		return row{"age_gate_parked": true, "dormant": true, "deferred_reason": cl.Reason, "deferred_since": now, "due_at": nil, "task_due_at": nil, "task_token": token(), "owner": nil, "lease_until": 0}
	case lease == "owner" && s.demote(m, w, now):
		next := token()
		binding := as[row](m["dispatch"])
		binding["queue"] = s.PrimaryQueue
		cl.Stop, cl.Reason = "deferred", "fresh_demoted"
		cl.Rewake = &pipelinehttp.Wake{Kind: w.Kind, Owner: w.Owner, Key: w.ID, Token: next, Queue: s.PrimaryQueue, Due: s.Clock.Now()}
		return row{"dispatch": binding, "task_token": next, "task_due_at": now, "wake_check_after": 0, "fresh_demoted": true}
	case number(m["due_at"]) > now:
		cl.Stop, cl.Reason = "deferred", "not_due"
		due := number(m["due_at"])
		next := token()
		cl.Rewake = &pipelinehttp.Wake{Key: w.ID, Kind: w.Kind, Owner: w.Owner, Token: next, Queue: text(as[row](m["dispatch"])["queue"]), Due: time.UnixMicro(int64(due * 1e6))}
		return row{key: next, "task_due_at": due}
	default:
		attempts := "claim_attempts"
		if w.Kind == "provider_stt" || w.Kind == "batch_final_pass" {
			attempts = "attempts"
		}
		return row{lease: w.Lock, "lease_until": now + 900, attempts: int64(number(m[attempts])) + 1}
	}
	return nil
}

func (s Store) demote(m row, w work, now float64) bool {
	if s.DemoteAfter <= 0 || s.FreshQueue == "" || s.PrimaryQueue == "" || w.Queue != s.FreshQueue || s.PrimaryQueue == s.FreshQueue {
		return false
	}
	if m["effects_only"] == true || m["summary_seen"] == true || number(as[row](m["first_week_summary"])["window_end_at"]) > now {
		return false
	}
	if policy := m["first_summary_policy"]; policy != nil && as[row](policy)["first_summary_enabled"] != true {
		return false
	}
	binding := as[row](m["dispatch"])
	first := number(m["first_pending_at"])
	return binding["queue"] == s.FreshQueue && first > 0 && now-first > s.DemoteAfter.Seconds()
}

package adminopstail

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) dossier(ctx context.Context, c apix.Call, uid string, record *Outcome) (Object, error) {
	fields, err := p.Customer.Dossier(ctx, c, uid)
	if err != nil {
		record.ErrorType = "LegalHoldAuthorityUnavailable"
		return nil, err
	}
	doc := pick(fields, "exists", "legal_hold_active", "account_deletion_exists")
	doc["uid"] = uid
	doc["profile"] = actionFields(fields, "created_at", "language", "time_zone", "last_active_at", "last_active_platform", "signup_platform", "platforms_used")
	doc["subscription"] = actionFields(object(fields["subscription"]), "plan", "status", "current_period_end")
	unavailable := []string{}
	if fields["exists"] == true {
		for _, section := range []string{"transcription", "transcription_credit", "conversation_health"} {
			value, readErr := p.section(ctx, c, uid, section)
			doc[section] = value
			if readErr != nil {
				doc[section] = nil
				unavailable = append(unavailable, section)
			}
		}
	}
	doc["unavailable_sections"] = unavailable
	record.Summary = pick(doc, "exists", "legal_hold_active")
	record.Summary["unavailable_sections"] = nil
	if len(unavailable) > 0 {
		record.Summary["unavailable_sections"] = strings.Join(unavailable, ",")
	}
	return doc, nil
}

func actionFields(fields Object, names ...string) Object {
	out := pick(fields, names...)
	for name, value := range out {
		if stamp, ok := value.(time.Time); ok {
			out[name] = actionStamp(stamp)
		}
	}
	return out
}

func (p Ports) section(ctx context.Context, c apix.Call, uid, name string) (Object, error) {
	now := p.Clock.Now()
	switch name {
	case "transcription":
		return p.Inspections.Transcription(ctx, c, uid, now)
	case "transcription_credit":
		raw, _, err := p.Balance.Credit(ctx, c, uid)
		if err != nil {
			return nil, err
		}
		return grantSummary(creditView(raw, now), p.Config.CreditEnabled), nil
	default:
		rows, err := p.Inspections.Trace(ctx, c, uid, now.Add(-30*24*time.Hour), now, 201)
		if err != nil {
			return nil, err
		}
		return healthSummary(rows, now), nil
	}
}

func grantSummary(grants []Object, enabled bool) Object {
	out := Object{"switch_enabled": enabled, "readable": true, "grants": len(grants), "active_grants": 0, "active_granted_seconds": 0, "next_expiry": nil}
	var seconds int64
	active := 0
	for _, row := range grants {
		if row["malformed"] != nil {
			out["readable"], out["grants"] = false, nil
			return out
		}
		if row["expired"] == true {
			continue
		}
		active++
		seconds += grantNumber(row, "seconds")
		if out["next_expiry"] == nil || text(row["expires"]) < text(out["next_expiry"]) {
			out["next_expiry"] = row["expires"]
		}
	}
	out["active_grants"], out["active_granted_seconds"] = active, seconds
	return out
}

func healthSummary(rows []Object, now time.Time) Object {
	out := Object{"window_days": 30, "scanned": min(len(rows), 200), "truncated": len(rows) > 200, "oldest_stuck_started_at": nil}
	counts := map[string]int{"last_7d": 0, "last_30d": 0, "open": 0, "stuck": 0, "failed": 0, "discarded": 0, "deleted": 0, "completed_without_transcript": 0}
	for _, row := range rows[:min(len(rows), 200)] {
		stamp, err := time.Parse(time.RFC3339Nano, text(row["started_at"]))
		if err != nil {
			continue
		}
		counts["last_30d"]++
		if now.Sub(stamp) <= 7*24*time.Hour {
			counts["last_7d"]++
		}
		for _, key := range []string{"failed", "discarded", "deleted"} {
			if row[key] == true {
				counts[key]++
			}
		}
		switch row["status"] {
		case "in_progress", "processing", "merging":
			counts["open"]++
			if now.Sub(stamp) >= time.Hour {
				counts["stuck"]++
				out["oldest_stuck_started_at"] = actionStamp(stamp)
			}
		case "completed":
			if row["has_transcript"] != true && row["discarded"] != true {
				counts["completed_without_transcript"]++
			}
		}
	}
	for key, n := range counts {
		out[key] = n
	}
	return out
}

func (p Ports) listHolds(ctx context.Context, c apix.Call, all bool, record *Outcome) (Object, error) {
	now := p.Clock.Now()
	rows, err := p.Customer.LegalHolds(ctx, c)
	if err != nil {
		return nil, err
	}
	overdue, missing := 0, 0
	holds := []Object{}
	for _, row := range rows {
		active := row["active"] == true
		if !active && !all {
			continue
		}
		due, valid := row["review_by"].(time.Time)
		row["review_overdue"] = active && valid && !due.After(now)
		if row["review_overdue"] == true {
			overdue++
		}
		row["missing_audit"] = text(row["ticket"]) == ""
		if row["missing_audit"] == true {
			missing++
		}
		for k, v := range row {
			if stamp, ok := v.(time.Time); ok {
				row[k] = actionStamp(stamp)
			}
		}
		holds = append(holds, row)
	}
	capped := len(rows) >= 2000
	record.Summary = Object{"holds": len(holds), "review_overdue": overdue, "missing_audit": missing, "capped": capped}
	return Object{"holds": holds, "scanned": len(rows), "capped": capped}, nil
}

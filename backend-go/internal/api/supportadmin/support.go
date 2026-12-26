package supportadmin

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (s service) lookup(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	account, err := s.ports.Accounts.ReadAccount(ctx, call, req.target, s.ports.Clock.Now())
	if err != nil {
		return apix.Output{}, unavailable("Support lookup unavailable")
	}
	state, err := s.ports.FairUse.State(ctx, call, req.target)
	if err != nil {
		return apix.Output{}, unavailable("Support lookup unavailable")
	}
	if invalidField(state.Fields, "stage") {
		return apix.Output{}, unavailable("Support lookup unavailable")
	}
	var remaining *json.Number
	if account.TranscriptionLimit != nil {
		left := max(0, float64(*account.TranscriptionLimit)-account.TranscriptionUsed)
		number := decimal(left)
		remaining = &number
	}
	return output(map[string]any{
		"uid": req.target.String(), "email": req.email, "plan": account.Plan,
		"last_active_at": cliStamp(account.LastActiveAt), "last_active_platform": account.LastActivePlatform,
		"transcription_seconds_used": decimal(account.TranscriptionUsed), "transcription_seconds_limit": account.TranscriptionLimit,
		"transcription_seconds_remaining": remaining, "fair_use_stage": stage(state),
	})
}

func (s service) trace(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	window := Window{From: req.attributes.WindowFrom, To: req.attributes.WindowTo}
	docs, err := s.ports.Conversations.ReadWindow(ctx, call, req.target, window, 51)
	if err != nil {
		return apix.Output{}, unavailable("Support trace unavailable")
	}
	rows := make([]map[string]any, 0, min(50, len(docs)))
	for _, row := range docs[:min(50, len(docs))] {
		rows = append(rows, TraceRow(row))
	}
	return output(map[string]any{"uid": req.target.String(), "email": req.email, "from": cliStamp(&window.From),
		"to": cliStamp(&window.To), "truncated": len(docs) > 50, "rows": rows})
}

// TraceRow projects only lifecycle metadata for both support transports.
func TraceRow(row ConversationMetadata) map[string]any {
	post := ""
	if row.PostprocessingStatus != nil {
		post = *row.PostprocessingStatus
	}
	processed := post == "completed" || (row.Status == "completed" && (post == "" || post == "not_started"))
	failed := row.Status == "failed" || post == "failed"
	var duration *json.Number
	if row.FinishedAt != nil {
		seconds := max(0, row.FinishedAt.Sub(row.StartedAt).Seconds())
		number := decimal(seconds)
		duration = &number
	}
	var failure *string
	if failed {
		value := "process"
		if processed {
			value = "save"
		}
		failure = &value
	}
	return map[string]any{
		"conversation_id": row.ID, "started_at": cliStamp(&row.StartedAt), "duration_seconds": duration,
		"status": row.Status, "postprocessing_status": row.PostprocessingStatus, "captured": true, "synced": true,
		"processed": processed, "saved": processed && row.Status == "completed" && !row.Discarded && !row.Deleted,
		"discarded": row.Discarded, "deleted": row.Deleted, "failed": failed, "failure_stage": failure,
		"audio_present": row.AudioPresent, "has_transcript": row.HasTranscript,
	}
}

func cliStamp(t *time.Time) any {
	if t == nil {
		return nil
	}
	if t.Nanosecond() == 0 {
		return t.UTC().Format(time.RFC3339)
	}
	return t.UTC().Format("2006-01-02T15:04:05.000000Z")
}

func storedTime(raw any) *time.Time {
	switch value := raw.(type) {
	case time.Time:
		utc := value.UTC()
		return &utc
	case string:
		for _, layout := range []string{time.RFC3339Nano, time.DateTime, "2006-01-02T15:04:05", time.DateOnly} {
			if timeValue, err := time.Parse(layout, value); err == nil {
				utc := timeValue.UTC()
				return &utc
			}
		}
	}
	return nil
}

// SupportUnit mounts the Firebase CLI separately from the service-account API.
func SupportUnit(p Ports) apix.Unit {
	s := service{ports: p}
	u := apix.Unit{Name: "support-cli", Reasons: []apix.Reason{reasonNotFound, reasonUnavailable}}
	for _, r := range []route{
		{"GET", "/v1/support/lookup", apix.AuthFirebaseUser, apix.DomainUserProfile, auditInspection, decodeLookup, s.lookup},
		{"GET", "/v1/support/trace", apix.AuthFirebaseUser, apix.DomainConversations, auditInspection, decodeTrace, s.trace},
	} {
		mounted := s.mount(r)
		mounted.Policy.Surface = apix.SurfaceInternalControlPlane
		mounted.Handle = apix.Typed(r.decode, s.supportRead(r), func(out apix.Output) apix.Output { return out })
		u.Routes = append(u.Routes, mounted)
	}
	return u
}

func (s service) supportRead(r route) handler {
	return func(ctx context.Context, c apix.Call, req request) (apix.Output, error) {
		actor := c.Principal()
		if actor.Class != apix.AuthFirebaseUser || actor.RateKey == "" || actor.RateKey != actor.Tenant {
			return apix.Output{}, fault(403, apix.ReasonForbidden, "Support access denied")
		}
		if err := s.resolve(ctx, c, &req); err != nil {
			return apix.Output{}, err
		}
		out, err := r.run(ctx, c, req)
		if err != nil {
			return apix.Output{}, err
		}
		row := LegacyAudit{ActorUID: actor.RateKey, Email: req.email, Target: req.target, Action: "lookup", From: req.attributes.WindowFrom, To: req.attributes.WindowTo}
		if !row.From.IsZero() {
			row.Action = "trace"
		}
		if err := s.ports.SupportLog.Legacy(ctx, c, row); err != nil {
			return apix.Output{}, unavailable("Support audit unavailable")
		}
		return out, nil
	}
}

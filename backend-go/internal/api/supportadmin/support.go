package supportadmin

import (
	"context"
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
	var remaining *float64
	if account.TranscriptionLimit != nil {
		left := max(0, float64(*account.TranscriptionLimit)-account.TranscriptionUsed)
		remaining = &left
	}
	return output(map[string]any{
		"uid": req.target.String(), "email": req.email, "plan": account.Plan,
		"last_active_at": account.LastActiveAt, "last_active_platform": account.LastActivePlatform,
		"transcription_seconds_used": account.TranscriptionUsed, "transcription_seconds_limit": account.TranscriptionLimit,
		"transcription_seconds_remaining": remaining, "fair_use_stage": stage(state), "deletion_blocks": req.state.DeletionBlocks,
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
		rows = append(rows, traceRow(row))
	}
	return output(map[string]any{"uid": req.target.String(), "email": req.email, "from": window.From,
		"to": window.To, "truncated": len(docs) > 50, "rows": rows, "deletion_blocks": req.state.DeletionBlocks})
}

func traceRow(row ConversationMetadata) map[string]any {
	post := ""
	if row.PostprocessingStatus != nil {
		post = *row.PostprocessingStatus
	}
	processed := post == "completed" || (row.Status == "completed" && (post == "" || post == "not_started"))
	failed := row.Status == "failed" || post == "failed"
	var duration *float64
	if row.FinishedAt != nil {
		seconds := max(0, row.FinishedAt.Sub(row.StartedAt).Seconds())
		duration = &seconds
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
		"conversation_id": row.ID, "started_at": row.StartedAt, "duration_seconds": duration,
		"status": row.Status, "postprocessing_status": row.PostprocessingStatus, "captured": true, "synced": true,
		"processed": processed, "saved": processed && row.Status == "completed" && !row.Discarded && !row.Deleted,
		"discarded": row.Discarded, "deleted": row.Deleted, "failed": failed, "failure_stage": failure,
		"audio_present": row.AudioPresent, "has_transcript": row.HasTranscript,
	}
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

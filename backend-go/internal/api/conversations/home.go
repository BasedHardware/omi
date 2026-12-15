package conversations

import (
	"strings"
	"time"
)

// RenderPage is Render plus the Home list step.
func RenderPage(row Detail, now time.Time) map[string]any {
	body := Render(row)
	anchor := row.CreatedAt
	if row.FinishedAt != nil {
		anchor = *row.FinishedAt
	}
	if row.Noise {
		body["home_step"] = "noise"
		return body
	}
	switch row.Status {
	case "completed":
		body["home_step"] = "ready"
		if row.SummaryFailed || row.Overdue {
			body["home_step"] = "failed"
		}
	case "processing", "merging":
		switch {
		case row.Transcribing:
			body["home_step"] = "transcribing"
		case now.Sub(anchor) > 6*time.Hour:
			body["home_step"] = "failed"
		case strings.TrimSpace(row.Title) == "":
			body["home_step"] = "transcribing"
		default:
			body["home_step"] = "writing_notes"
		}
	}
	return body
}

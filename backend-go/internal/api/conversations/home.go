package conversations

import (
	"strings"
	"time"
)

func renderPage(row Detail, now time.Time) map[string]any {
	body := Render(row)
	anchor := row.CreatedAt
	if row.FinishedAt != nil {
		anchor = *row.FinishedAt
	}
	switch row.Status {
	case "completed":
		body["home_step"] = "ready"
		if row.SummaryFailed {
			if now.Sub(anchor) <= 7*24*time.Hour {
				body["home_step"] = "failed"
			} else {
				body["summary_retryable"] = false
				if len(row.Segments) == 0 && strings.TrimSpace(row.Title) == "" && strings.TrimSpace(row.Overview) == "" {
					body["home_step"] = "noise"
				}
			}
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

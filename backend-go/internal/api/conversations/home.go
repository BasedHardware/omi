package conversations

import (
	"strings"
	"time"
)

func renderPage(row Detail, now time.Time) map[string]any {
	body := Render(row)
	switch row.Status {
	case "completed":
		body["home_step"] = "ready"
	case "processing", "merging":
		anchor := row.CreatedAt
		if row.FinishedAt != nil {
			anchor = *row.FinishedAt
		}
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

package conversationviews

import (
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// RenderOptions supplies already-read data from the same committed revision.
type RenderOptions struct {
	// Version is the server commit timestamp. Zero leaves updated_at null.
	Version time.Time
	// ApplyHold selects the starred response's hold presentation.
	ApplyHold bool
	// Segments replaces the stored transcript with hydrated standard transcript rows.
	Segments []any
	// Photos supplies hydrated standard photo documents.
	Photos []map[string]any
	// AppResults replaces the inline app results when supplied.
	AppResults []any
}

// RenderCommitted renders a committed standard Firestore row without performing reads or writes.
func RenderCommitted(fields map[string]any, opts RenderOptions) (map[string]any, error) {
	row, err := storedProjection(fields)
	if err != nil {
		return nil, ErrUnsupported
	}
	if row.ID == "" || row.MergedInto != "" {
		return nil, ErrMissing
	}
	if row.Protection != "" && row.Protection != "standard" {
		return nil, crypt.ErrUnreadable
	}
	if opts.Segments != nil {
		row.Transcript, row.Compressed = opts.Segments, false
	}
	if opts.AppResults != nil {
		row.AppResults, err = appResults(opts.AppResults)
		if err != nil {
			return nil, err
		}
	}
	var projector Store
	detail, err := projector.decodeDetail("", row, opts.Version, true, row.canProjectLegacyPending())
	if err != nil {
		return nil, err
	}
	if opts.ApplyHold {
		applyHoldTitle(&detail, row)
	}
	for _, fields := range opts.Photos {
		photo, err := decodePhoto(fields)
		if err != nil {
			return nil, err
		}
		detail.Photos = append(detail.Photos, photo)
	}
	if row.HasPhotos && opts.Photos == nil {
		return nil, ErrUnsupported
	}
	return conversations.Render(detail), nil
}

func applyHoldTitle(detail *Detail, row storedDetail) {
	fallback := regexp.MustCompile(`(?i)^discussion (notes|[0-9]+)$`)
	matched := fallback.MatchString(strings.Join(strings.Fields(detail.Title), " "))
	if matched && strings.TrimSpace(row.UserTitle) == "" && !row.Structured.hasNotes() {
		detail.Title = ""
	}
}

func (note storedNote) hasNotes() bool {
	if strings.TrimSpace(note.Overview) != "" || strings.TrimSpace(note.Gist) != "" ||
		len(note.Events) != 0 || len(note.ActionItems) != 0 {
		return true
	}
	for _, item := range note.Sections {
		section, ok := item.(map[string]any)
		if !ok {
			continue
		}
		if body, ok := section["body_markdown"].(string); ok && strings.TrimSpace(body) != "" {
			return true
		}
	}
	return false
}

func category(raw any) *string {
	value, ok := raw.(string)
	if !ok {
		return nil
	}
	switch value {
	case "personal", "education", "health", "finance", "legal", "philosophy", "spiritual", "science",
		"entrepreneurship", "parenting", "romantic", "travel", "inspiration", "technology", "business",
		"social", "work", "sports", "politics", "literature", "history", "architecture", "music", "weather",
		"news", "entertainment", "psychology", "real", "design", "family", "economics", "environment", "other":
		return &value
	}
	return nil
}

func appResults(raw any) ([]conversations.AppResult, error) {
	if raw == nil {
		return nil, nil
	}
	items, ok := raw.([]any)
	if !ok {
		return nil, ErrUnsupported
	}
	results := make([]conversations.AppResult, 0, len(items))
	for _, item := range items {
		fields, ok := item.(map[string]any)
		if !ok {
			return nil, ErrUnsupported
		}
		content, ok := fields["content"].(string)
		if !ok {
			return nil, ErrUnsupported
		}
		valid := true
		id := projectedField[string](fields, "app_id", &valid)
		if _, present := fields["app_id"]; !valid || !present {
			return nil, ErrUnsupported
		}
		results = append(results, conversations.AppResult{AppID: id, Content: content})
	}
	return results, nil
}

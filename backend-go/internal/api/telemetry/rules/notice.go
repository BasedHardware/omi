package rules

import (
	"bytes"
	"encoding/json"
	"strings"
	"time"
)

// Notice is the scheduled-maintenance notice (backend/utils/maintenance_notice.py).
type Notice struct {
	ID        string
	Title     string
	Body      string
	ShowUntil time.Time
	CtaText   string
	CtaURL    string
}

// DefaultNotice is DEFAULT_NOTICE: the copy used when the flag rule carries no payload.
func DefaultNotice() Notice {
	return Notice{
		ID:        "maintenance-2026-12-05",
		Title:     "Scheduled maintenance Saturday Dec 5, 3–5 AM ET",
		Body:      "Syncing may pause briefly; your recordings are safe on your device and will sync automatically afterward.",
		ShowUntil: time.Date(2026, 12, 6, 10, 0, 0, 0, time.UTC),
		CtaText:   "Help Center",
		CtaURL:    "https://help.omi.me",
	}
}

// ParseNotice is parse_notice: no payload means the default copy; a payload must be a JSON
// object carrying id, title, body and an offset-carrying show_until, with an https cta_url
// when one is given. A malformed payload is no notice at all, never the wrong date.
func ParseNotice(payload string) (Notice, bool) {
	if payload == "" {
		return DefaultNotice(), true
	}
	decoder := json.NewDecoder(bytes.NewReader([]byte(payload)))
	decoder.UseNumber()
	var data map[string]any
	if err := decoder.Decode(&data); err != nil || data == nil || decoder.More() {
		return Notice{}, false
	}
	ok := true
	field := func(name, fallback string) string {
		value, present := data[name]
		if !present {
			return fallback
		}
		text, isText := value.(string)
		ok = ok && isText && strings.TrimSpace(text) != ""
		return strings.TrimSpace(text)
	}
	for _, required := range []string{"id", "title", "body", "show_until"} {
		if _, present := data[required]; !present {
			return Notice{}, false
		}
	}
	defaults := DefaultNotice()
	showUntil, aware, parsed := ParseISO(field("show_until", ""))
	out := Notice{
		ShowUntil: showUntil,
		CtaURL:    field("cta_url", defaults.CtaURL),
		ID:        field("id", defaults.ID),
		Title:     field("title", defaults.Title),
		Body:      field("body", defaults.Body),
		CtaText:   field("cta_text", defaults.CtaText),
	}
	if !ok || !parsed || !aware || !strings.HasPrefix(out.CtaURL, "https://") {
		return Notice{}, false
	}
	return out, true
}

// ActiveNotice is _notice_from_payload: the parsed notice while now is before its stop.
func ActiveNotice(payload string, now time.Time) (Notice, bool) {
	notice, ok := ParseNotice(payload)
	if !ok || !now.Before(notice.ShowUntil) {
		return Notice{}, false
	}
	return notice, true
}

// NoticeIDs is notice_ids: the ids the dismiss route accepts without an announcement
// document: the default notice's and, when the rule has a valid payload, that payload's.
func NoticeIDs(rulePayload string) []string {
	ids := []string{DefaultNotice().ID}
	if rulePayload == "" {
		return ids
	}
	if notice, ok := ParseNotice(rulePayload); ok && notice.ID != ids[0] {
		ids = append(ids, notice.ID)
	}
	return ids
}

// NoticeAnnouncement is as_announcement: the mobile shape of a notice, a dismissible
// top-priority announcement with title and body and no call to action.
func NoticeAnnouncement(n Notice) Announcement {
	showUntil := n.ShowUntil
	return Announcement{
		ID: n.ID, Type: AnnouncementGeneral, CreatedAt: time.Date(2026, 12, 2, 0, 0, 0, 0, time.UTC), Active: true,
		Targeting: &Targeting{Trigger: TriggerImmediate},
		Display:   &Display{Priority: 1000, ExpiresAt: &showUntil, Dismissible: true, ShowOnce: true},
		Content:   map[string]any{"title": n.Title, "body": n.Body},
	}
}

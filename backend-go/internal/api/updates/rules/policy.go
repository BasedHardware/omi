package rules

import (
	"encoding/json"
	"strconv"
	"strings"
	"time"
)

// DefaultDownloadURL is where an absent or malformed policy sends a client: the stable
// download route, which exists before any recovery page does.
const DefaultDownloadURL = "https://api.omi.me/v2/desktop/download/latest?channel=stable"

// Policy is the server-controlled desktop update banner.
type Policy struct {
	ID       string
	Active   bool
	Severity string
	// MaximumBuild and LatestBuild are optional build numbers.
	MaximumBuild *int64
	LatestBuild  *int64
	Title        Text
	Message      Text
	CTAText      string
	DownloadURL  string
	CanDismiss   bool
	// Platforms is null on the wire for the default policy and a list otherwise.
	Platforms    []string
	HasPlatforms bool
}

// DefaultPolicy is the inactive policy: no banner.
func DefaultPolicy() Policy {
	return Policy{ID: "current", Severity: "none", CTAText: "Download latest", DownloadURL: DefaultDownloadURL, CanDismiss: true}
}

func policyInt(value any) *int64 {
	if n, ok := asInt(value); ok {
		return &n
	}
	text, ok := value.(string)
	if !ok {
		return nil
	}
	parsed, ok := pyInt(text)
	if !ok {
		return nil
	}
	n, err := strconv.ParseInt(parsed.digits, 10, 64)
	if err != nil {
		return nil
	}
	if parsed.negative {
		n = -n
	}
	return &n
}

func policyText(value any) Text {
	text, ok := value.(string)
	if !ok || trimPy(text) == "" {
		return Text{}
	}
	return Text{Value: trimPy(text), Set: true}
}

func policyURL(value any) Text {
	candidate := policyText(value)
	if !candidate.Set {
		return Text{}
	}
	u, ok := parseURL(candidate.Value)
	if !ok || (u.scheme != "http" && u.scheme != "https") || u.authority == "" {
		return Text{}
	}
	return candidate
}

// normalizePolicy reads the stored policy document leniently: a field of the wrong type
// takes its default, so a hand-edited document can never break the route.
func normalizePolicy(doc map[string]any) Policy {
	policy := DefaultPolicy()
	if id := policyText(doc["id"]); id.Set {
		policy.ID = id.Value
	}
	policy.Active = boolOf(doc["active"])
	if severity := policyText(doc["severity"]); severity.Value == "banner" || severity.Value == "required" {
		policy.Severity = severity.Value
	}
	if policy.MaximumBuild = policyInt(doc["maximum_build_number"]); policy.MaximumBuild == nil {
		policy.MaximumBuild = policyInt(doc["minimum_build_number"])
	}
	policy.LatestBuild = policyInt(doc["latest_build_number"])
	policy.Title, policy.Message = policyText(doc["title"]), policyText(doc["message"])
	if cta := policyText(doc["cta_text"]); cta.Set {
		policy.CTAText = cta.Value
	}
	if url := policyURL(doc["download_url"]); url.Set {
		policy.DownloadURL = url.Value
	}
	if dismiss, ok := doc["can_dismiss"].(bool); ok {
		policy.CanDismiss = dismiss
	}
	policy.Platforms, policy.HasPlatforms = []string{}, true
	if items, ok := doc["platforms"].([]any); ok {
		for _, item := range items {
			if text := policyText(item); text.Set {
				policy.Platforms = append(policy.Platforms, text.Value)
			}
		}
	}
	return policy
}

// PolicyFor decides the banner for one client. It is the default (no banner) when there is
// no document, when the policy names other platforms, when the client's build is above the
// policy's maximum, or when the policy is inactive.
func PolicyFor(doc map[string]any, exists bool, currentBuild *int64, platform Platform) Policy {
	if !exists {
		return DefaultPolicy()
	}
	policy := normalizePolicy(doc)
	applies := len(policy.Platforms) == 0
	for _, name := range policy.Platforms {
		applies = applies || name == string(platform)
	}
	above := currentBuild != nil && policy.MaximumBuild != nil && *currentBuild > *policy.MaximumBuild
	if !applies || above || !policy.Active {
		return DefaultPolicy()
	}
	return policy
}

// Notice is a scheduled-maintenance notice.
type Notice struct {
	ID        string
	Title     string
	Body      string
	ShowUntil time.Time
	CTAText   string
	CTAURL    string
}

// DefaultNotice is the copy used when the notice rule carries no payload.
func DefaultNotice() Notice {
	return Notice{
		ID:        "maintenance-2026-12-05",
		Title:     "Scheduled maintenance Saturday Dec 5, 3–5 AM ET",
		Body:      "Syncing may pause briefly; your recordings are safe on your device and will sync automatically afterward.",
		ShowUntil: time.Date(2026, 12, 6, 10, 0, 0, 0, time.UTC),
		CTAText:   "Help Center",
		CTAURL:    "https://help.omi.me",
	}
}

// ParseNotice reads a notice rule's payload. No payload is the default copy. A payload must
// carry id, title, body and show_until, so a moved notice never inherits the old stop; a
// malformed one is no notice at all rather than the wrong date.
func ParseNotice(payload string) (Notice, bool) {
	if payload == "" {
		return DefaultNotice(), true
	}
	var data map[string]any
	if err := json.Unmarshal([]byte(payload), &data); err != nil || data == nil {
		return Notice{}, false
	}
	notice := DefaultNotice()
	fields := []struct {
		name     string
		into     *string
		required bool
	}{
		{"id", &notice.ID, true}, {"title", &notice.Title, true}, {"body", &notice.Body, true},
		{"cta_text", &notice.CTAText, false}, {"cta_url", &notice.CTAURL, false},
	}
	until, ok := data["show_until"].(string)
	stop, err := time.Parse(time.RFC3339Nano, strings.Replace(trimPy(until), " ", "T", 1))
	if !ok || err != nil {
		return Notice{}, false
	}
	notice.ShowUntil = stop
	for _, field := range fields {
		value, present := data[field.name]
		if !present {
			if field.required {
				return Notice{}, false
			}
			continue
		}
		text, isText := value.(string)
		if !isText || trimPy(text) == "" {
			return Notice{}, false
		}
		*field.into = trimPy(text)
	}
	return notice, strings.HasPrefix(notice.CTAURL, "https://")
}

// OverlayNotice applies a maintenance notice to the macOS policy: a required update prompt
// keeps precedence; otherwise a notice that is still within its window replaces the banner.
func OverlayNotice(policy Policy, platform Platform, notice *Notice, now time.Time) Policy {
	if platform != MacOS || (policy.Active && policy.Severity == "required") {
		return policy
	}
	if notice == nil || !now.Before(notice.ShowUntil) {
		return policy
	}
	return Policy{
		ID: notice.ID, Active: true, Severity: "banner",
		Title: Text{Value: notice.Title, Set: true}, Message: Text{Value: notice.Body, Set: true},
		CTAText: notice.CTAText, DownloadURL: notice.CTAURL, CanDismiss: true,
		Platforms: []string{}, HasPlatforms: true,
	}
}

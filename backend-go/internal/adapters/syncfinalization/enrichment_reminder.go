package syncfinalization

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

// Only unbound numeric speakers are supported here. The model cannot upgrade
// them to verified owners. Refuse identity-bearing evidence before any POST.
type reminderSource struct {
	turns                 []turn
	start                 time.Time
	zone                  string
	speakers, fingerprint string
}

func (n TextNotes) reminderSource(raw []json.RawMessage, turns []turn) (*reminderSource, error) {
	source := &reminderSource{turns: turns, start: n.StartedAt, zone: n.CaptureTimezone}
	if !n.RecordedStart.IsZero() {
		source.start = n.RecordedStart
	}
	evidence := make([][]any, 0, len(turns))
	for i, t := range turns {
		var fields map[string]any
		if json.Unmarshal(raw[i], &fields) != nil || !unboundReminder(t, fields) {
			return nil, finalization.ErrInvalid
		}
		evidence = append(evidence, []any{t.ID, *t.Speaker, fields["speaker_id_scope"], false, nil, nil, fields["speaker_identity_status"], nil})
	}
	source.speakers = "speaker-role-map-v1:" + evidenceDigest(evidence)[:32]
	source.fingerprint = evidenceDigest([]any{source.start, source.zone, source.speakers, turns})
	return source, nil
}

func unboundReminder(t turn, fields map[string]any) bool {
	if t.Start == nil || t.End == nil || math.Abs(*t.Start) > 1e9 || math.Abs(*t.End) > 1e9 || fields["is_user"] != false || strings.IndexFunc(t.ID+t.Scope, func(r rune) bool { return r > 126 }) >= 0 {
		return false
	}
	if status := fields["speaker_identity_status"]; status != nil && status != "unknown" {
		return false
	}
	for _, k := range []string{"person_id", "speaker_label_source", "speaker_match_source"} {
		if fields[k] != nil {
			return false
		}
	}
	return true
}

func evidenceDigest(v any) string {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return ""
	}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(pythonSpacing(strings.TrimSuffix(buf.String(), "\n")))))
}

// Python stores transcript offsets as floats even for integral seconds.
func offsetNumber(v float64) json.Number {
	s := strconv.FormatFloat(v, 'f', -1, 64)
	if math.Abs(v) < 1e-4 && v != 0 {
		s = strconv.FormatFloat(v, 'e', -1, 64)
	} else if !strings.Contains(s, ".") {
		s += ".0"
	}
	return json.Number(s)
}

var directReminder = regexp.MustCompile(`(?i)^(?:please\s+)?(?:hey\s+omi[,!]?\s+)?(?:remind me\b|don['’]?t let me forget\b)`)

func (s *reminderSource) cited(ids []string, expression string) (time.Time, string, bool) {
	wanted := map[string]bool{}
	for _, id := range ids {
		wanted[id] = true
	}
	matched := expression == ""
	fold := cases.Fold()
	first := math.Inf(1)
	evidence := make([][]any, 0, len(wanted))
	for _, t := range s.turns {
		if !wanted[t.ID] {
			continue
		}
		if !directReminder.MatchString(strings.TrimSpace(t.Text)) {
			return time.Time{}, "", false
		}
		matched = matched || strings.Contains(fold.String(t.Text), fold.String(expression))
		first = min(first, *t.Start)
		evidence = append(evidence, []any{t.ID, offsetNumber(*t.Start), offsetNumber(*t.End), t.Text})
	}
	if !matched || len(evidence) == 0 || len(evidence) != len(wanted) {
		return time.Time{}, "", false
	}
	return s.start.UTC().Add(time.Duration(math.RoundToEven(max(0, first)*1e6)) * time.Microsecond), evidenceDigest(evidence), true
}

func (s *reminderSource) prepare(item, raw map[string]any, now time.Time) bool {
	intent, ok := raw["reminder_intent"].(map[string]any)
	if !ok || intent["kind"] != "explicit_reminder" || item["candidate_action"] == "update" || item["candidate_action"] == "complete" {
		return false
	}
	for key := range intent {
		if key != "kind" && key != "due_expression" {
			return false
		}
	}
	expression, valid := intent["due_expression"].(string)
	if (!valid && intent["due_expression"] != nil) || utf8.RuneCountInString(expression) > 512 {
		return false
	}
	ids, valid := item["source_segment_ids"].([]string)
	if !valid {
		return false
	}
	source, revision, ok := s.cited(ids, expression)
	if !ok {
		return false
	}
	due := resolveReminderDue(expression, source, s.zone)
	context, valid := item["context"].(string)
	if !valid && item["context"] != nil {
		return false
	}
	if date, yes := due["date"].(string); yes && !strings.Contains(context, date) {
		context = strings.TrimSpace(context + " Due " + date + " (all day, " + s.zone + ").")
	}
	if due["kind"] == "unresolved" && !strings.Contains(context, expression) {
		context = strings.TrimSpace(context + " Date needs review: " + expression + ".")
	}
	if !strings.HasPrefix(context, "Review speaker:") {
		context = strings.TrimSpace("Review speaker: confirm who requested this reminder. " + context)
	}
	item["context"], item["due"], item["due_at"] = context, due, due["instant"]
	item["capture_kind"], item["capture_owner"], item["concrete_deliverable"], item["ownership_confidence"] = "explicit_command", "unknown", true, 0.0
	item["reminder_intent"] = map[string]any{"kind": "explicit_reminder", "due_expression": intent["due_expression"]}
	item["reminder_origin"] = map[string]any{"policy_revision": "explicit-reminders-v1", "input_revision": revision, "speaker_evidence_revision": s.speakers, "source_at": source, "extracted_at": now, "review_reason": "owner_unresolved"}
	return true
}

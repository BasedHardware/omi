package syncfinalization

import (
	"bytes"
	"encoding/json"
	"strconv"
	"strings"
	"time"
	"unicode"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
	"golang.org/x/text/width"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

type turn struct {
	ID      string   `json:"id"`
	Text    string   `json:"text"`
	Speaker *int     `json:"speaker_id"`
	Scope   string   `json:"speaker_id_scope"`
	Person  string   `json:"person_id"`
	Owner   bool     `json:"is_user"`
	Start   *float64 `json:"start"`
	End     *float64 `json:"end"`
}

// resolve builds the legacy shaped prefix only where canonical_prompt_segments
// cannot fold across sources and there are no identities to project.
func (n TextNotes) resolve(raw []json.RawMessage) (TextEvidence, []turn, map[string]bool, error) {
	zone, err := time.LoadLocation(n.Timezone)
	if err != nil || n.Timezone == "" || n.Timezone == "Local" || n.Language == "" || len(raw) == 0 {
		return TextEvidence{}, nil, nil, finalization.ErrInvalid
	}
	segments := make([]turn, len(raw))
	ids := make(map[string]bool, len(raw))
	for i, b := range raw {
		s := &segments[i]
		if json.Unmarshal(b, s) != nil || s.ID == "" || ids[s.ID] || strings.TrimSpace(s.Text) == "" ||
			s.Speaker == nil || *s.Speaker < 0 || s.Owner || s.Person != "" || s.Scope != segments[0].Scope {
			return TextEvidence{}, nil, nil, finalization.ErrInvalid
		}
		ids[s.ID] = true
	}
	body, speakers, err := renderTurns(segments)
	if err != nil {
		return TextEvidence{}, nil, nil, err
	}
	local := n.StartedAt.In(zone)
	label := n.Timezone
	if label != "UTC" {
		label += " (UTC" + local.Format("-07:00") + ")"
	}
	header := struct {
		Started  string             `json:"started_at"`
		Timezone string             `json:"timezone"`
		Language string             `json:"language"`
		Speakers map[string]*string `json:"speaker_map"`
		Calendar *string            `json:"expected_calendar"`
		Listing  *string            `json:"observed_screen_listing"`
		Photos   string             `json:"photo_descriptions"`
	}{Started: local.Format("Mon 2 Jan 2006, 15:04 ") + label, Timezone: n.Timezone, Language: n.Language, Speakers: speakers}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err = enc.Encode(header); err != nil {
		return TextEvidence{}, nil, nil, err
	}
	context := pythonSpacing(buf.String()) + "FULL TRANSCRIPT\n" + body
	name := strings.Join(strings.FieldsFunc(n.ProfileName, func(r rune) bool { return unicode.IsControl(r) || unicode.IsSpace(r) }), " ")
	e := TextEvidence{Profile: n.Profile, Words: wordCount(context), ShapedContext: context, StartedAt: n.StartedAt,
		ResponseLanguage: n.ResponseLanguage, Timezone: n.Timezone, AccountOwnerName: name, KnownSpellings: n.KnownSpellings,
		WriterRules: n.WriterRules, OpenTasks: n.OpenTasks, MeetingContext: n.MeetingContext}
	if name != "" {
		e.OwnerNames = []string{name}
	}
	e.taskCapture = n.TaskCapture
	if n.TaskCapture && n.ExplicitReminders {
		e.reminders, err = n.reminderSource(raw, segments)
		if err != nil {
			return TextEvidence{}, nil, nil, err
		}
	}
	return e, segments, ids, nil
}

const wakeMarker = "<omi-wake-word-invocation/>"

func renderTurns(segments []turn) (string, map[string]*string, error) {
	keys := make(map[int]string)
	speakers := make(map[string]*string)
	marked := wakeTurns(segments)
	lines := make([]string, len(segments))
	previous := ""
	escape := func(s string) string { return strings.ReplaceAll(s, wakeMarker, "&lt;omi-wake-word-invocation/&gt;") }
	for i, s := range segments {
		key := keys[*s.Speaker]
		if key == "" {
			if len(keys) == 8 {
				return "", nil, finalization.ErrInvalid
			} // overflow requires the "others" projection
			key = "c" + strconv.Itoa(len(keys))
			keys[*s.Speaker] = key
			speakers[key] = nil
		}
		header := "[" + escape(s.ID)
		if key != previous {
			header += " " + key
		}
		header += "] "
		if marked[i] {
			header += wakeMarker + " "
		}
		lines[i] = header + escape(strings.TrimSpace(s.Text))
		previous = key
	}
	return strings.Join(lines, "\n\n"), speakers, nil
}

// Match the evidence-backed hey + omi/omie/omni prefixes, including welded
// words. A split invocation needs adjacent turns with known times.
func wakeTurns(segments []turn) []bool {
	marked := make([]bool, len(segments))
	hey := -1
	fold := cases.Fold()
	variant := func(s string) bool { return strings.HasPrefix(s, "omi") || strings.HasPrefix(s, "omni") }
	for i, s := range segments {
		text := fold.String(norm.NFKC.String(s.Text))
		for _, word := range strings.FieldsFunc(text, func(r rune) bool { return !unicode.IsLetter(r) && !unicode.IsNumber(r) }) {
			if strings.HasPrefix(word, "hey") && variant(word[3:]) {
				marked[i] = true
			}
			if hey >= 0 && variant(word) && adjacent(segments, hey, i) {
				marked[hey], marked[i] = true, true
			}
			hey = -1
			if word == "hey" {
				hey = i
			}
		}
	}
	return marked
}

func adjacent(segments []turn, a, b int) bool {
	end, start := segments[a].End, segments[b].Start
	return a == b || (b == a+1 && end != nil && start != nil && *start-*end <= 2)
}

func wordCount(s string) int {
	wide, total := 0, 0
	for _, r := range s {
		total++
		switch width.LookupRune(r).Kind() {
		case width.EastAsianWide, width.EastAsianFullwidth, width.EastAsianHalfwidth:
			wide++
		case width.Neutral, width.EastAsianAmbiguous, width.EastAsianNarrow:
			// Counted only in the denominator.
		}
	}
	if wide*10 > total*3 {
		return wide / 2
	}
	return len(strings.Fields(s))
}

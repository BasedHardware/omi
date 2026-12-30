package speech

import (
	"encoding/json"
	"errors"
	"fmt"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/scriptwords"
)

type vendorReply struct {
	Text       json.RawMessage    `json:"text"`
	Duration   json.RawMessage    `json:"duration_ms"`
	Utterances []*vendorUtterance `json:"utterances"`
}

type vendorUtterance struct {
	Text     string          `json:"text"`
	Start    float64         `json:"start_ms"`
	Duration float64         `json:"duration_ms"`
	Speaker  json.RawMessage `json:"speaker"`
	Language string          `json:"language"`
}

// Python defaults missing fields, but explicit null is neither text nor a timestamp.
func (u *vendorUtterance) UnmarshalJSON(data []byte) error {
	type plain vendorUtterance
	wire := struct {
		*plain
		Text     *string  `json:"text"`
		Start    *float64 `json:"start_ms"`
		Duration *float64 `json:"duration_ms"`
	}{(*plain)(u), &u.Text, &u.Start, &u.Duration}
	if err := json.Unmarshal(data, &wire); err != nil {
		return err
	}
	if wire.Text == nil || (strings.TrimSpace(u.Text) != "" && (wire.Start == nil || wire.Duration == nil)) {
		return errInvalidReply
	}
	return nil
}

type languageVote struct {
	words    int
	duration float64
}

var errInvalidReply = errors.New("speech: invalid Modulate reply")

func parseReply(body []byte, fallback string) (Transcript, error) {
	var raw vendorReply
	if json.Unmarshal(body, &raw) != nil || raw.Utterances == nil {
		return Transcript{}, errInvalidReply
	}
	out := Transcript{Utterances: make([]Utterance, 0, len(raw.Utterances))}
	hasLong := false
	speakerFallback := false
	for _, utt := range raw.Utterances {
		if utt == nil {
			return Transcript{}, errInvalidReply
		}
		text := strings.TrimSpace(utt.Text)
		if text == "" {
			continue
		}
		var speaker int
		if json.Unmarshal(utt.Speaker, &speaker) != nil || speaker < 1 {
			speakerFallback = true
			speaker = 1
		}
		out.Utterances = append(out.Utterances, Utterance{
			Text: text, Start: utt.Start / 1000, End: (utt.Start + utt.Duration) / 1000,
			Speaker: fmt.Sprintf("SPEAKER_%02d", speaker-1), Language: utt.Language,
		})
		hasLong = hasLong || len(strings.Fields(text)) >= 3
	}
	if len(out.Utterances) == 0 && !raw.validSilence() {
		return Transcript{}, errInvalidReply
	}
	for index := range out.Utterances {
		out.Utterances[index].SpeakerFallback = speakerFallback
	}
	out.AudioDurationMS = reportedDuration(raw.Duration)
	out.Language = detectLanguage(raw.Utterances, hasLong, fallback)
	return out, nil
}

// Untrusted optional metadata must not change the success of parsing a transcript.
func reportedDuration(raw json.RawMessage) float64 {
	var ms float64
	if json.Unmarshal(raw, &ms) != nil || ms <= 0 {
		return 0
	}
	return ms
}

// CoversAudio allows half a second for the provider's duration estimate.
// A missing or zero duration is inconclusive even on a shorter clip.
func (t Transcript) CoversAudio(seconds float64) bool {
	return t.AudioDurationMS > 0 && t.AudioDurationMS >= (seconds-0.5)*1000
}

func (raw vendorReply) validSilence() bool {
	var text *string
	if json.Unmarshal(raw.Text, &text) == nil && text != nil {
		return strings.TrimSpace(*text) == ""
	}
	if len(raw.Utterances) > 0 {
		return true
	}
	// The JSON object already parsed, so the first byte identifies numeric values
	// without accepting quoted numbers or requiring conversion to float64.
	return len(raw.Duration) > 0 &&
		(raw.Duration[0] == '-' || (raw.Duration[0] >= '0' && raw.Duration[0] <= '9'))
}

func detectLanguage(utterances []*vendorUtterance, hasLong bool, fallback string) string {
	totals := make(map[string]languageVote)
	order := make([]string, 0)
	spoken := make([]scriptwords.Speech, 0, len(utterances))
	for _, utt := range utterances {
		words := len(strings.Fields(utt.Text))
		lang, _, _ := strings.Cut(strings.ToLower(utt.Language), "-")
		lang, _, _ = strings.Cut(lang, "_")
		if words > 0 {
			spoken = append(spoken, scriptwords.Speech{Language: lang, Text: utt.Text, Duration: max(0, utt.Duration)})
		}
		if lang == "" || words == 0 || (hasLong && words < 3) {
			continue
		}
		vote, found := totals[lang]
		if !found {
			order = append(order, lang)
		}
		totals[lang] = languageVote{words: vote.words + words, duration: vote.duration + max(0, utt.Duration)}
	}
	if lang := scriptwords.MainLanguage(spoken); lang != "" {
		return lang
	}
	best := languageVote{}
	winner := fallback
	if winner == "" {
		winner = "multi"
	}
	for _, lang := range order {
		vote := totals[lang]
		if vote.words > best.words || (vote.words == best.words && vote.duration > best.duration) {
			best, winner = vote, lang
		}
	}
	return winner
}

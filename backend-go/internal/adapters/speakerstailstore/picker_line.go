package speakerstailstore

import (
	"errors"
	"math"
	"strconv"
	"strings"

	"github.com/google/uuid"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var errLine = errors.New("invalid recording line")

func measure(v any) (float64, error) {
	switch n := v.(type) {
	case int64:
		return float64(n), nil
	case float64:
		if !math.IsNaN(n) && !math.IsInf(n, 0) {
			return n, nil
		}
	case bool:
		if n {
			return 1, nil
		}
		return 0, nil
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(n), 64)
		if err == nil {
			return measure(f)
		}
	}
	return 0, errLine
}

func whole(v any) (int, error) {
	if n, ok := v.(int64); ok {
		return int(n), nil
	}
	n, err := measure(v)
	if err != nil || float64(int(n)) != n {
		return 0, errLine
	}
	return int(n), nil
}

func boolean(m row, key string, def bool) (bool, error) {
	raw, ok := m[key]
	if !ok {
		return def, nil
	}
	switch raw {
	case true, int64(1), 1.0:
		return true, nil
	case false, int64(0), 0.0:
		return false, nil
	}
	switch strings.ToLower(str(raw)) {
	case "1", "yes", "on", "true", "t", "y":
		return true, nil
	case "0", "no", "off", "false", "f", "n":
		return false, nil
	}
	return false, errLine
}

func lineIdentity(id string, index int, m row) (api.PickerLine, error) {
	var l api.PickerLine
	var ok bool
	l.Text, ok = m["text"].(string)
	if !ok {
		return l, errLine
	}
	for key, dst := range map[string]**string{
		"original_text":        &l.Original,
		"speaker":              &l.Speaker,
		"speaker_id_scope":     &l.Scope,
		"person_id":            &l.Person,
		"speaker_label_source": &l.Label,
		"stt_provider":         &l.Provider,
		"speaker_match_source": &l.Match,
		"audio_alignment":      &l.Alignment,
		"recurring_voice_id":   &l.Recurring,
	} {
		if m[key] != nil {
			s, valid := m[key].(string)
			if !valid {
				return l, errLine
			}
			*dst = &s
		}
	}
	l.ID = str(m["id"])
	if l.ID == "" {
		if present(m["id"]) {
			return l, errLine
		}
		l.ID = uuid.NewSHA1(uuid.NameSpaceURL, []byte("omi/conversations/"+id+"/transcript-segments/"+strconv.Itoa(index))).String()
	}
	l.Stream = canonical(str(m["speaker"]))
	if _, exists := m["speaker"]; !exists {
		l.Speaker = new("SPEAKER_00")
	}
	return l, speakerNumbers(&l, m)
}

func speakerNumbers(l *api.PickerLine, m row) error {
	if m["speaker_id"] != nil {
		n, err := whole(m["speaker_id"])
		if err != nil {
			return err
		}
		l.SpeakerID = n
	} else {
		if _, exists := m["is_user"]; !exists {
			return errLine
		}
		_, suffix, _ := strings.Cut(str(m["speaker"]), "_")
		if n, err := strconv.Atoi(strings.TrimSpace(suffix)); err == nil {
			l.SpeakerID = n
		}
	}
	if m["audio_capture_run"] != nil {
		n, err := whole(m["audio_capture_run"])
		if err != nil {
			return err
		}
		l.Run = &n
	}
	return nil
}

func pickerLine(id string, index int, m row) (api.PickerLine, error) {
	l, err := lineIdentity(id, index, m)
	if err != nil {
		return l, err
	}
	start, err := measure(m["start"])
	if err != nil {
		return l, err
	}
	end, err := measure(m["end"])
	if err != nil {
		return l, err
	}
	l.Start, l.End = apix.Float(start), apix.Float(end)
	l.User, err = boolean(m, "is_user", false)
	if err != nil {
		return l, err
	}
	l.Processed, err = boolean(m, "speech_profile_processed", true)
	if err != nil {
		return l, err
	}
	if raw, exists := m["speaker_identity_status"]; exists {
		var ok bool
		l.Status, ok = raw.(string)
		if !ok {
			return l, errLine
		}
	} else if m["is_user"] == true {
		l.Status = "user"
	} else {
		l.Status = "unknown"
	}
	if l.Label != nil && *l.Label != "auto" && *l.Label != "manual" && *l.Label != "carried" {
		return l, errLine
	}
	if !l.User && str(m["person_id"]) == "" {
		l.Label = nil
	} else if l.Label == nil && str(m["speaker_match_source"]) != "" {
		l.Label = new("auto")
	}
	if err := checkEvidence(m); err != nil {
		return l, err
	}
	return l, extras(&l, m)
}

func extras(l *api.PickerLine, m row) error {
	if raw, ok := m["translations"]; !ok || raw != nil {
		l.Translations = []api.Translation{}
		if ok && array(raw) == nil {
			return errLine
		}
		for _, item := range array(raw) {
			t := object(item)
			lang, valid := t["lang"].(string)
			text, ok := t["text"].(string)
			if !valid || !ok {
				return errLine
			}
			l.Translations = append(l.Translations, api.Translation{Lang: lang, Text: text})
		}
	}
	return voiceCandidates(l, m)
}

func voiceCandidates(l *api.PickerLine, m row) error {
	if raw := m["voice_candidates"]; raw != nil {
		candidates := []api.VoiceCandidate{}
		if array(raw) == nil {
			return errLine
		}
		for _, item := range array(raw) {
			c, ok := item.(row)
			if !ok {
				return errLine
			}
			v, err := candidate(c)
			if err != nil {
				return err
			}
			candidates = append(candidates, v)
		}
		l.Candidates = &candidates
	}
	return nil
}

// assignment_segments resolves missing speaker numbers before history filtering.
// Python validates lines with an existing number only if they will be shown.
func validateLegacy(m row) error {
	raw := m["transcript_segments"]
	if present(raw) && array(raw) == nil {
		return errLine
	}
	for i, item := range array(raw) {
		seg := object(item)
		if seg["speaker_id"] == nil {
			if _, err := pickerLine(str(m["id"]), i, seg); err != nil {
				return err
			}
		}
	}
	return nil
}

func pickerLines(id string, m row, disabled bool, origin float64) ([]api.PickerLine, error) {
	raw := array(m["transcript_segments"])
	var changed map[int]string
	if !disabled && !present(m["v3_derived"]) {
		changed = asServed(m, origin)
	}
	lines := make([]api.PickerLine, 0, len(raw))
	for i, item := range raw {
		replacement, trimmed := changed[i]
		if trimmed && replacement == "" {
			continue
		}
		line, err := pickerLine(id, i, object(item))
		if err != nil {
			return nil, err
		}
		if trimmed {
			line.Text = replacement
		}
		lines = append(lines, line)
	}
	return lines, nil
}

// The segment model validates excluded evidence fields too.
func checkEvidence(m row) error {
	for _, k := range []string{"speaker_word_seconds", "audio_capture_start", "audio_capture_end"} {
		if m[k] != nil {
			if _, err := measure(m[k]); err != nil {
				return err
			}
		}
	}
	for _, k := range []string{"audio_source", "speaker_match_scores"} {
		if _, ok := m[k].(row); m[k] != nil && !ok {
			return errLine
		}
	}
	return nil
}

func candidate(c row) (api.VoiceCandidate, error) {
	var v api.VoiceCandidate
	for key, dst := range map[string]**any{"person_id": &v.Person, "level": &v.Level, "suggest": &v.Suggest} {
		value, ok := c[key]
		if !ok {
			continue
		}
		switch n := value.(type) {
		case nil, string, int64, bool:
		case float64:
			value = apix.Float(n)
		default:
			return v, errLine
		}
		*dst = &value
	}
	return v, nil
}

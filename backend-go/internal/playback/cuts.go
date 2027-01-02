package playback

import "time"

// RecordingCuts mirrors own_windows. Applied deletions always win. A card
// protects only its own bounded claims against pending cuts. For a whole-file
// read (empty card), all claims count. The caller checks claimant markers.
// A false result means invalid data and forbids the entire source.
func RecordingCuts(recording Doc, card string) ([][2]time.Time, bool) {
	applied, err := readCuts(recording, "deleted_spans", false)
	if err != nil {
		return nil, false
	}
	pending, err := readCuts(recording, "send_blocked_spans", true)
	if err != nil || len(pending) == 0 {
		return applied, err == nil
	}
	claims, err := Rows(recording["claims"])
	if err != nil {
		return nil, false
	}
	for _, claim := range claims {
		if card != "" && claim["conversation_id"] != card || claim["start"] == nil || claim["end"] == nil {
			continue
		}
		a, ok := Instant(claim["start"])
		b, valid := Instant(claim["end"])
		if !ok || !valid || b.Before(a) {
			return nil, false
		}
		if a.Before(b) {
			pending = subtractClaim(pending, a, b)
		}
	}
	return append(applied, pending...), true
}

func readCuts(recording Doc, key string, points bool) ([][2]time.Time, error) {
	raw, present := recording[key]
	if !present {
		return nil, nil
	}
	spans, err := Rows(raw)
	if err != nil || raw == nil {
		return nil, ErrInvalid
	}
	cuts := make([][2]time.Time, 0, len(spans))
	for _, span := range spans {
		a, ok := Instant(span["start"])
		b, valid := Instant(span["end"])
		if !ok || !valid || b.Before(a) || !points && a.Equal(b) {
			return nil, ErrInvalid
		}
		if a.Equal(b) {
			b = a.Add(time.Microsecond)
		}
		cuts = append(cuts, [2]time.Time{a, b})
	}
	return cuts, nil
}

func subtractClaim(pending [][2]time.Time, start, end time.Time) [][2]time.Time {
	var out [][2]time.Time
	for _, w := range pending {
		if !w[0].Before(end) || !w[1].After(start) {
			out = append(out, w)
			continue
		}
		if w[0].Before(start) {
			out = append(out, [2]time.Time{w[0], start})
		}
		if w[1].After(end) {
			out = append(out, [2]time.Time{end, w[1]})
		}
	}
	return out
}

package speakerstore

import (
	"context"
	"fmt"
	"strconv"
	"strings"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type voiceGroup struct {
	speaker int
	ids     []string
	parts   []fields
	blocked bool
}

func speakerNumber(m fields) int {
	if n, ok := m["speaker_id"].(int64); ok {
		return int(n)
	}
	_, suffix, _ := strings.Cut(field[string](m, "speaker"), "_")
	n, err := strconv.Atoi(strings.TrimSpace(suffix))
	if err != nil {
		return 0
	}
	return n
}

// Speaker keys are strings. A rejection also participates in the
// generation comparison under the integer spelling of its speaker ID.
func rejectedVoices(receipt fields) map[int]bool {
	positive, negative := map[int]int64{}, map[int]int64{}
	consider := func(n int, m fields) {
		gen := field[int64](m, "generation")
		decisions := positive
		if truthy(m["rejection"]) {
			decisions = negative
		}
		if prev, ok := decisions[n]; !ok || gen > prev {
			decisions[n] = gen
		}
	}
	for key, v := range fieldMap(receipt["speakers"]) {
		n, err := strconv.Atoi(strings.TrimSpace(key))
		if m := fieldMap(v); err == nil && m != nil {
			consider(n, m)
		}
	}
	for _, v := range fieldMap(receipt["segments"]) {
		m := fieldMap(v)
		if n, ok := m["speaker_id"].(int64); ok && !truthy(m["segment_only"]) {
			consider(int(n), m)
		}
	}
	rejected := map[int]bool{}
	for n, gen := range negative {
		other, ok := positive[n]
		rejected[n] = gen >= 0 && (!ok || gen >= other)
	}
	return rejected
}

func groups(cid string, segments []any, receipt fields, ignored map[int]bool) ([]voiceGroup, error) {
	var result []voiceGroup
	indexes := map[int]int{}
	rejected := rejectedVoices(receipt)
	for i, raw := range segments {
		m := fieldMap(raw)
		if m == nil {
			return nil, speakers.ErrInvalidState
		}
		n := speakerNumber(m)
		if n < 0 || n == 99 || ignored[n] {
			continue
		}
		if _, ok := fieldMap(receipt["speakers"])[strconv.Itoa(n)]; ok {
			continue
		}
		pos, seen := indexes[n]
		if !seen {
			pos = len(result)
			indexes[n] = pos
			result = append(result, voiceGroup{speaker: n, blocked: rejected[n]})
		}
		g := &result[pos]
		id := field[string](m, "id")
		if id == "" {
			name := fmt.Sprintf("omi/conversations/%s/transcript-segments/%d", cid, i)
			id = uuid.NewSHA1(uuid.NameSpaceURL, []byte(name)).String()
		}
		if _, ok := fieldMap(receipt["segments"])[id]; ok || truthy(m["is_user"]) || m["person_id"] != nil {
			g.blocked = true
		}
		g.ids = append(g.ids, id)
		g.parts = append(g.parts, m)
	}
	return result, nil
}

func (s *Store) matchConversation(ctx context.Context, uid string, m fields, h history, limit int) ([]api.Match, error) {
	cid := field[string](m, "id")
	candidates, err := s.candidates(uid, cid, m, h.ignored[cid])
	if err != nil {
		return nil, err
	}
	var out []api.Match
	var cache map[string]clipVector
	for _, g := range candidates {
		if err = ctx.Err(); err != nil {
			return nil, err
		}
		if g.blocked {
			continue
		}
		if cache == nil {
			cache, err = s.embeddingCache(ctx, uid, cid)
			if err != nil || len(cache) == 0 {
				return nil, err
			}
		}
		level := g.level(cache, h, s.MatchThreshold)
		if level == "" {
			continue
		}
		match, ok, e := g.clip(m, level)
		if e != nil {
			return nil, e
		}
		if ok {
			out = append(out, match)
		}
		if len(out) >= limit {
			break
		}
	}
	return out, nil
}

func (g voiceGroup) level(cache map[string]clipVector, h history, threshold float64) string {
	pooled := make([]float64, len(h.target))
	seconds := 0.0
	for _, id := range g.ids {
		v := cache[id]
		if v.seconds < 1 || len(v.unit) != len(pooled) {
			continue
		}
		for i, x := range v.unit {
			pooled[i] += x * v.seconds
		}
		seconds += v.seconds
	}
	if seconds < 5 {
		return ""
	}
	pooled = normalize(pooled)
	best := distance(pooled, h.target)
	if best >= threshold {
		return ""
	}
	for _, other := range h.competitors {
		if distance(pooled, other)-best < .10 {
			return ""
		}
	}
	if best < threshold-.10 {
		return "strong"
	}
	return "likely"
}

func clipNumber(v any) (float64, error) {
	if !truthy(v) {
		return 0, nil
	}
	switch x := v.(type) {
	case int64, float64:
		return number(v), nil
	case string:
		return strconv.ParseFloat(x, 64)
	case bool:
		return 1, nil
	default:
		return 0, speakers.ErrInvalidState
	}
}

func (g voiceGroup) clip(m fields, level string) (api.Match, bool, error) {
	var match api.Match
	var total, start, end float64
	longest := -1.0
	for _, seg := range g.parts {
		a, err := clipNumber(seg["start"])
		if err != nil {
			return match, false, err
		}
		b, err := clipNumber(seg["end"])
		if err != nil {
			return match, false, err
		}
		d := max(0, b-a)
		total += d
		if d > longest {
			longest = d
			start = max(0, a)
			end = min(b, start+10)
		}
	}
	if end <= start {
		return match, false, nil
	}
	structured := fieldMap(m["structured"])
	title, ok := structured["title"].(string)
	if structured == nil && truthy(m["structured"]) || !ok && truthy(structured["title"]) {
		return match, false, speakers.ErrInvalidState
	}
	return api.Match{
		ConversationID: field[string](m, "id"), Title: title, StartedAt: pyvalue.DateTime(m["started_at"]), SpeakerID: g.speaker,
		TalkSeconds: apix.Float(total), SegmentIDs: g.ids, ClipStart: apix.Float(start), ClipEnd: apix.Float(end), MatchLevel: level,
	}, true, nil
}

func (s *Store) candidates(uid, cid string, m fields, ignored map[int]bool) ([]voiceGroup, error) {
	var receipt fields
	if raw := m["manual_speaker_assignments"]; truthy(raw) {
		v, err := s.Reveal(s.Codec, uid, raw, truthy(m["manual_speaker_assignments_compressed"]))
		// Python discards a receipt that cannot be decoded. A readable
		// receipt with an invalid section fails during assignment instead.
		if err == nil {
			receipt = fieldMap(v)
		}
		for _, key := range []string{"speakers", "segments"} {
			if truthy(receipt[key]) && fieldMap(receipt[key]) == nil {
				return nil, speakers.ErrInvalidState
			}
		}
	}
	return groups(cid, field[[]any](m, "transcript_segments"), receipt, ignored)
}

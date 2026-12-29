package convwritestore

import (
	"cmp"
	"context"
	"encoding/json"
	"maps"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type turn struct {
	Speaker int     `json:"speaker_id"`
	Scope   *string `json:"speaker_id_scope"`
	Person  *string `json:"person_id"`
	Owner   bool    `json:"is_user"`
	Text    string  `json:"text"`
	Start   float64 `json:"start"`
	End     float64 `json:"end"`
}

type transcript struct {
	ID         string `json:"id"`
	Turns      []turn `json:"transcript_segments"`
	Resolution struct {
		Status string `json:"status"`
		IDs    []int  `json:"participant_speaker_ids"`
	} `json:"speaker_resolution"`
}

var unnamed = regexp.MustCompile(`(?i)^(speaker[ _]?[A-Z0-9]+|unknown speaker|speaker)$`)

// Analytics resolves assigned people by document id, including dismissed people.
func (s *Polls) Analytics(ctx context.Context, c apix.Call, e convwrite.Edit) (map[string]any, error) {
	rec, err := s.load(ctx, c, e, true)
	if err != nil {
		return nil, err
	}
	body, err := s.Render(rec.data, s.Clock.Now(), false)
	if err != nil {
		return nil, err
	}
	var card transcript
	if err = json.Unmarshal(body, &card); err != nil {
		return nil, err
	}
	people := map[string]string{}
	for _, t := range card.Turns {
		if t.Person != nil && *t.Person != "" {
			people[*t.Person] = ""
		}
	}
	if len(people) == 0 {
		return card.stats(people), nil
	}
	ids := slices.Sorted(maps.Keys(people))
	err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		docs, lookupErr := tx.GetMany("people", ids)
		if lookupErr != nil {
			return lookupErr
		}
		for i, snapshot := range docs {
			if snapshot.Exists {
				addProfile(people, ids[i], snapshot.Fields)
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return card.stats(people), nil
}

type voice struct {
	id     int
	scope  string
	scoped bool
}

func (t turn) voice() voice {
	v := voice{id: t.Speaker}
	if t.Scope != nil {
		v.scope, v.scoped = *t.Scope, true
	}
	return v
}
func (t turn) name(names map[string]string) string {
	switch {
	case t.Speaker == 99:
		return "Omi"
	case t.Owner:
		return "You"
	case t.Person != nil:
		return names[*t.Person]
	default:
		return ""
	}
}

func speakerLabel(n int) string {
	col := ""
	for n > 0 {
		n--
		col = string(rune('A'+n%26)) + col
		n /= 26
	}
	return "Speaker " + col
}

// Labels use first appearance. The eight-voice guard ranks only unnamed
// speakers and reserves one slot for all unretained voices together.
func (card transcript) labels(names map[string]string) map[voice]string {
	labels := map[voice]string{}
	protected := map[voice]bool{}
	seconds := map[voice]float64{}
	var order []voice
	for _, t := range card.Turns {
		v := t.voice()
		if _, seen := seconds[v]; !seen {
			order = append(order, v)
		}
		seconds[v] += max(0, t.End-t.Start)
		if t.name(names) != "" {
			protected[v] = true
		}
		if !t.Owner && t.Speaker != 99 && labels[v] == "" {
			labels[v] = speakerLabel(len(labels) + 1)
		}
	}
	unknown := slices.DeleteFunc(order, func(v voice) bool { return protected[v] })
	if len(unknown) > 8 {
		slices.SortStableFunc(unknown, func(a, b voice) int { return cmp.Compare(seconds[b], seconds[a]) })
		for i, v := range unknown {
			if i >= 7 || seconds[v] < 3 {
				labels[v] = "Others"
			}
		}
	}
	return labels
}

type speakerStats struct {
	label        string
	person       *string
	owner, count bool
	seconds      float64
	words        int
}

func (card transcript) stats(names map[string]string) map[string]any {
	labels := card.labels(names)
	rows := map[any]*speakerStats{}
	var ranked []*speakerStats
	resolved := card.Resolution.Status == "resolved" || card.Resolution.Status == "capture"
	for _, t := range card.Turns {
		v := t.voice()
		name := t.name(names)
		label := cmp.Or(name, labels[v])
		var key any = v
		switch {
		case t.Owner:
			key = "user"
		case t.Person != nil && *t.Person != "":
			key = "person:" + *t.Person
		case label == "Others":
			key = "others"
		}
		stats := rows[key]
		if stats == nil {
			stats = &speakerStats{}
			rows[key] = stats
			ranked = append(ranked, stats)
		}
		stats.label, stats.person, stats.owner = label, t.Person, t.Owner
		eligible := card.Resolution.IDs == nil || slices.Contains(card.Resolution.IDs, t.Speaker)
		stats.count = stats.count || name != "Omi" && (name != "" || resolved && label != "Others" && eligible)
		stats.seconds += max(0, t.End-t.Start)
		stats.words += len(strings.Fields(t.Text))
	}
	return totals(card.ID, ranked)
}

func rounded(f float64, digits int) json.Number {
	v := strings.TrimRight(strconv.FormatFloat(f, 'f', digits, 64), "0")
	if strings.HasSuffix(v, ".") {
		v += "0"
	}
	return json.Number(v)
}
func ratio(n, d float64, digits int) json.Number {
	if d <= 0 {
		return "0.0"
	}
	return rounded(n/d, digits)
}

func totals(id string, ranked []*speakerStats) map[string]any {
	var seconds float64
	count, words := 0, 0
	for _, r := range ranked {
		seconds += r.seconds
		words += r.words
		if r.count {
			count++
		}
	}
	slices.SortStableFunc(ranked, func(a, b *speakerStats) int {
		return cmp.Or(cmp.Compare(b.seconds, a.seconds), cmp.Compare(b.words, a.words), cmp.Compare(a.label, b.label))
	})
	speakers := make([]map[string]any, 0, len(ranked))
	for _, r := range ranked {
		speakers = append(speakers, map[string]any{"speaker": r.label, "person_id": r.person, "is_user": r.owner, "talk_seconds": rounded(r.seconds, 1), "word_count": r.words, "words_per_minute": ratio(float64(r.words), r.seconds/60, 1), "talk_share": ratio(r.seconds, seconds, 3)})
	}
	return map[string]any{"conversation_id": id, "total_seconds": rounded(seconds, 1), "total_words": words, "words_per_minute": ratio(float64(words), seconds/60, 1), "speaker_count": count, "speakers": speakers}
}

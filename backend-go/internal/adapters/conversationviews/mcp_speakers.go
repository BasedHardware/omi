package conversationviews

import (
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// display_participants assigns keys from the whole conversation, before
// selecting hits. A name belongs only to the segment carrying the binding.
type speechVoice struct {
	raw     any
	scope   any
	missing int
}

var genericName = regexp.MustCompile("(?i)^(?:speaker[ _]?[a-z0-9]+|unknown speaker|speaker)$")

func speechIdentity(seg mcpDoc, i int) (speechVoice, string) {
	v := speechVoice{}
	if scope, ok := seg["speaker_id_scope"].(string); ok {
		v.scope = scope
	}
	switch raw := seg["speaker_id"].(type) {
	case string, int64:
		v.raw = raw
	case int:
		v.raw = int64(raw)
	default:
		v.missing = i + 1
	}
	switch {
	case v.raw == int64(99):
		return v, "Omi"
	case seg["is_user"] == true:
		return v, "You"
	case mcpValue[string](seg["person_id"]) != "":
		name := strings.TrimSpace(mcpValue[string](seg["person_name"]))
		if !genericName.MatchString(name) {
			return v, name
		}
	}
	return v, ""
}

func speakerColumn(i int) string {
	if i < 26 {
		return string("ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i])
	}
	return speakerColumn(i/26-1) + speakerColumn(i%26)
}

type speechParticipant struct {
	speakerDisplay
	named   bool
	seconds float64
}

func snippetSpeakers(segs []mcpDoc) []speakerDisplay {
	voices := map[speechVoice]*speechParticipant{}
	order := make([]*speechParticipant, 0)
	assigned := make([]*speechParticipant, len(segs))
	out := make([]speakerDisplay, len(segs))
	labels := 0
	for i, seg := range segs {
		v, name := speechIdentity(seg, i)
		p := voices[v]
		if p == nil {
			p = &speechParticipant{}
			p.key = "c" + strconv.Itoa(len(order))
			order = append(order, p)
			voices[v] = p
		}
		if p.label == "" && seg["is_user"] != true && v.raw != int64(99) {
			if v.raw == nil {
				p.label = "Unknown speaker"
			} else {
				p.label = "Speaker " + speakerColumn(labels)
				labels++
			}
		}
		start, _ := mcpSeconds(seg["start"])
		end, _ := mcpSeconds(seg["end"])
		p.seconds += max(0, end-start)
		p.named = p.named || name != ""
		assigned[i] = p
		out[i] = speakerDisplay{p.key, name}
	}
	collapseSpeakers(order)
	for i, p := range assigned {
		if out[i].label == "" {
			out[i] = p.speakerDisplay
		}
	}
	return out
}

// Beyond eight unnamed voices, retain the seven longest with at least
// three seconds of speech. Equal durations preserve first appearance.
func collapseSpeakers(order []*speechParticipant) {
	unknown := slices.DeleteFunc(order, func(p *speechParticipant) bool { return p.named })
	if len(unknown) <= 8 {
		return
	}
	slices.SortStableFunc(unknown, func(a, b *speechParticipant) int {
		if a.seconds > b.seconds {
			return -1
		}
		if a.seconds < b.seconds {
			return 1
		}
		return 0
	})
	for i, p := range unknown {
		if i >= 7 || p.seconds < 3 {
			p.speakerDisplay = speakerDisplay{"others", "Others"}
		}
	}
}

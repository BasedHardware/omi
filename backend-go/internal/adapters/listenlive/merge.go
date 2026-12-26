package listenlive

import (
	"bytes"
	"encoding/json"
	"math"
	"regexp"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

// Accept records a successful ordered send. Constructing a frame or
// receiving token endpoints does not establish acknowledged audio.
func (r *Replay) Accept(first int64, frame soniox.Frame) error {
	n := int64(len(frame.Data))
	if r.Err() != nil || first != r.accepted || !frame.Binary || n == 0 || n%2 != 0 || r.accepted+n/2 > 16000*60*60*4 {
		return ErrFenced
	}
	r.accepted += n / 2
	return nil
}

type proof struct {
	id         string
	start, end float64
}

var label = regexp.MustCompile(`^SPEAKER_([0-9]{2}|[1-9][0-9]{2,})$`)

func (r *Replay) word(id string, w soniox.Segment) (segment, error) {
	if id == "" || len(id) > 128 || !label.MatchString(w.Speaker) || w.IsUser || w.PersonID != nil ||
		w.Abstain || len(w.Ranges) == 0 || len(w.Ranges) > 256 || !plain(w.Text) ||
		w.Start != w.Ranges[0][0] || w.End != w.Ranges[len(w.Ranges)-1][1] {
		return segment{}, ErrFenced
	}
	last := w.Start
	for _, span := range w.Ranges {
		if !(span[0] == last && span[0] >= 0 && span[0] < span[1] && span[1]*16000 <= float64(r.accepted)) {
			return segment{}, ErrFenced
		}
		if math.Trunc(span[0]*16000) != span[0]*16000 || math.Trunc(span[1]*16000) != span[1]*16000 {
			return segment{}, ErrFenced
		}
		last = span[1]
	}
	origin := float64(r.b.Origin.UnixMicro()) / 1e6
	start, end := origin+w.Start, origin+w.End
	if end <= start {
		return segment{}, ErrFenced
	}
	return segment{ID: id, Text: w.Text, Speaker: w.Speaker, Scope: r.b.Connection + ":0", Start: start - origin, End: end - origin, CaptureStart: &start, CaptureEnd: &end}, nil
}

// Refuse text that could require multilingual or multi-sentence repair.
func plain(text string) bool {
	return text != "" && len(text) <= 4096 && strings.TrimSpace(text) == text && !strings.Contains(text, "  ") &&
		!strings.ContainsAny(text[:len(text)-1], ".!?,") && !strings.Contains(text, " ,") && !strings.Contains(text, " .") && !strings.Contains(text, " ?") &&
		strings.IndexFunc(text, func(ch rune) bool { return ch < 32 || ch > 126 }) < 0
}

type segment struct {
	ID           string   `json:"id"`
	Text         string   `json:"text"`
	Speaker      string   `json:"speaker"`
	SpeakerID    int      `json:"speaker_id"`
	Scope        string   `json:"speaker_id_scope"`
	Start        float64  `json:"start"`
	End          float64  `json:"end"`
	CaptureStart *float64 `json:"audio_capture_start,omitempty"`
	CaptureEnd   *float64 `json:"audio_capture_end,omitempty"`
}

// client is a positive wire allowlist. Never forward an encrypted document,
// private timing, provider word ranges, or in-memory capture evidence.
func (s segment) client() row {
	return row{"id": s.ID, "text": s.Text, "speaker": s.Speaker, "speaker_id": float64(s.SpeakerID),
		"speaker_id_scope": s.Scope, "start": s.Start, "end": s.End, "stt_provider": "soniox",
		"is_user": false, "person_id": nil, "speaker_label_source": nil, "translations": []any{},
		"speech_profile_processed": true, "speaker_match_source": nil, "speaker_identity_status": "unknown", "audio_capture_run": float64(0)}
}

func (s segment) stored() row {
	out := s.client()
	if s.CaptureStart != nil && s.CaptureEnd != nil {
		out["audio_capture_start"], out["audio_capture_end"] = *s.CaptureStart, *s.CaptureEnd
	}
	return out
}

// Compare complete JSON objects so an unknown, edited or missing field is
// never silently dropped by the typed decoder.
func sameJSON(a, b row) bool {
	left, err := json.Marshal(a)
	right, other := json.Marshal(b)
	return err == nil && other == nil && bytes.Equal(left, right)
}

func (s segment) valid(b Binding, raw row) bool {
	if s.ID == "" || !label.MatchString(s.Speaker) || s.Scope != b.Connection+":0" || !plain(s.Text) ||
		s.Start < 0 || s.Start >= s.End || s.End > 4*60*60 || !sameJSON(s.stored(), raw) {
		return false
	}
	if s.CaptureStart == nil {
		return true
	}
	origin := float64(b.Origin.UnixMicro()) / 1e6
	return *s.CaptureStart-origin == s.Start && *s.CaptureEnd-origin == s.End
}

type receipt struct {
	Commits [][]string `json:"commits"`
}
type transcript struct {
	lines    []segment
	prior    receipt
	seen     map[string]bool
	speakers map[string]int
}

// Delta is exposed only after the transaction has committed. Removed IDs are
// merge bookkeeping, not an extra field on the list sent over the socket.
type Delta struct {
	Segments []map[string]any `json:"segments"`
	Removed  []string         `json:"removed"`
}

func (t *transcript) merge(fresh segment, tail proof) (Delta, proof, error) {
	n := len(t.lines)
	if t.seen[fresh.ID] {
		return Delta{}, tail, nil
	}
	id, known := t.speakers[fresh.Speaker]
	if !known {
		id = len(t.speakers)
		if id >= 99 {
			return Delta{}, proof{}, ErrFenced
		}
	}
	fresh.SpeakerID = id
	anchor := n - 1
	// Late, overlapping and long-gap callbacks need other Python repair rules.
	for i := n - 1; i >= 0; i-- {
		s := t.lines[i]
		if fresh.Start <= s.End {
			return Delta{}, proof{}, ErrFenced
		}
		if fresh.Start-s.End >= 3 {
			break
		}
		if s.Speaker == fresh.Speaker {
			anchor = i
			break
		}
	}
	p := proof{fresh.ID, *fresh.CaptureStart, *fresh.CaptureEnd}
	delta := Delta{Removed: []string{}}
	if anchor >= 0 {
		a := &t.lines[anchor]
		if a.Speaker == fresh.Speaker {
			return t.absorb(anchor, fresh, tail)
		}
		// The only cross-speaker transitions admitted cannot move words in
		// TranscriptSegment.combine_segments.
		if fresh.Start-a.End < 3 && !complete(a.Text) && (!complete(fresh.Text) || len(fresh.Text) > len(a.Text)) {
			return Delta{}, proof{}, ErrFenced
		}
		delta.Segments = append(delta.Segments, a.client())
	}
	t.lines = append(t.lines, fresh)
	delta.Segments = append(delta.Segments, fresh.client())
	return delta, p, nil
}

func (t *transcript) absorb(anchor int, fresh segment, tail proof) (Delta, proof, error) {
	a := &t.lines[anchor]
	var p proof
	if fresh.Start-a.End >= 3 || len(a.Text) >= 125 || !plain(a.Text+" "+fresh.Text) {
		return Delta{}, proof{}, ErrFenced
	}
	// A single acknowledged run covers both words only when the committed
	// tail still matches our last receiver-side proof. No proof from disk.
	// An ambiguous commit can leave an older proof in memory, even after a
	// duplicate retry. The transaction's actual last line must corroborate it.
	if anchor == len(t.lines)-1 && a.CaptureStart != nil && tail == (proof{a.ID, *a.CaptureStart, *a.CaptureEnd}) {
		a.CaptureEnd = fresh.CaptureEnd
		p = proof{a.ID, *a.CaptureStart, *a.CaptureEnd}
	} else {
		a.CaptureStart, a.CaptureEnd = nil, nil
		p = proof{}
	}
	if anchor != len(t.lines)-1 {
		p = tail
	}
	a.End = fresh.End
	a.Text += " " + fresh.Text
	t.prior.Commits = append(t.prior.Commits, []string{fresh.ID})
	t.prior.Commits = t.prior.Commits[max(0, len(t.prior.Commits)-2):]
	return Delta{[]row{a.client()}, []string{fresh.ID}}, p, nil
}

func complete(s string) bool {
	return s[0] >= 'A' && s[0] <= 'Z' && strings.ContainsAny(s[len(s)-1:], ".!?")
}

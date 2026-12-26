package listenlive

import (
	"bytes"
	"context"
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"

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
	provider := w.Provider
	switch provider {
	case "":
		provider = "soniox"
	case "parakeet", "modulate":
		// Both transports supply one utterance interval, without word timings.
		w.Ranges = [][2]float64{{w.Start, w.End}}
	default:
		return segment{}, ErrFenced
	}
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
	return segment{Provider: provider, ID: id, Text: w.Text, Speaker: w.Speaker, Scope: r.b.Connection + ":0", Start: start - origin, End: end - origin, CaptureStart: &start, CaptureEnd: &end}, nil
}

// Refuse text that could require multilingual or multi-sentence repair.
func plain(text string) bool {
	return text != "" && len(text) <= 4096 && strings.TrimSpace(text) == text && !strings.Contains(text, "  ") &&
		!strings.ContainsAny(text[:len(text)-1], ".!?,") && !strings.Contains(text, " ,") && !strings.Contains(text, " .") && !strings.Contains(text, " ?") &&
		strings.IndexFunc(text, func(ch rune) bool { return ch < 32 || ch > 126 }) < 0
}

type segment struct {
	Provider     string   `json:"stt_provider"`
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
		"speaker_id_scope": s.Scope, "start": s.Start, "end": s.End, "stt_provider": s.Provider,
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
	if (s.Provider != "soniox" && s.Provider != "modulate" && s.Provider != "parakeet") || s.ID == "" || !label.MatchString(s.Speaker) || s.Scope != b.Connection+":0" || !plain(s.Text) ||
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
		if s.Provider != fresh.Provider {
			return Delta{}, proof{}, ErrFenced
		}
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

func (r *Replay) mergeBrowser(fresh segment) (*transcript, Delta, proof, error) {
	c := r.browser
	if len(c.lines) > 0 && c.lines[0].Scope != fresh.Scope {
		old := c.lines[0]
		if len(c.lines) != 1 || old.End >= fresh.Start || old.Provider != fresh.Provider && c.switchedScope == "" {
			return nil, Delta{}, proof{}, ErrFenced
		}
		// A new provider connection has its own speaker namespace, even
		// when both sockets use SPEAKER_00 for their first utterance.
		fresh.SpeakerID = 1
		return &transcript{lines: []segment{old, fresh}}, Delta{Segments: []row{old.client(), fresh.client()}}, proof{}, nil
	}
	t := transcript{prior: c.receipt, lines: append([]segment(nil), c.lines...), speakers: map[string]int{}, seen: map[string]bool{}}
	for _, line := range c.lines {
		t.speakers[line.Speaker] = line.SpeakerID
		t.seen[line.ID] = true
	}
	delta, next, err := t.merge(fresh, r.tail)
	if err != nil {
		return nil, Delta{}, proof{}, err
	}
	return &t, delta, next, nil
}

func (r *Replay) appendBrowser(ctx context.Context, word soniox.Segment) (Delta, error) {
	if r.custom {
		return r.suggestion(ctx, word)
	}
	c := r.browser
	fresh, err := r.word(uuid.NewString(), word)
	if err != nil || c.audioAt.IsZero() || word.End*16000 > float64(r.accepted-c.epochStart) {
		return Delta{}, ErrFenced
	}
	offset := c.audioAt.Sub(r.b.Origin).Seconds()
	if !c.idleOrigin.IsZero() {
		offset = c.idleOrigin.Sub(r.b.Origin).Seconds() + float64(c.epochStart)/16000
	}
	capture := float64(c.audioAt.UnixMicro())/1e6 - c.firstDuration
	if c.switchedScope != "" {
		fresh.Scope = c.switchedScope
		elapsed := float64(c.epochStart) / 16000
		offset += elapsed
		capture += elapsed
	}
	fresh.Start, fresh.End = offset+word.Start, offset+word.End
	*fresh.CaptureStart, *fresh.CaptureEnd = capture+word.Start, capture+word.End
	t, delta, next, err := r.mergeBrowser(fresh)
	if err != nil {
		return Delta{}, err
	}
	return r.commitBrowser(ctx, fresh, t, delta, next)
}

func (r *Replay) commitBrowser(ctx context.Context, fresh segment, t *transcript, delta Delta, next proof) (Delta, error) {
	c := r.browser
	stored := make([]row, len(t.lines))
	for i, s := range t.lines {
		stored[i] = s.stored()
		delete(stored[i], "audio_capture_run")
	}
	for _, line := range delta.Segments {
		delete(line, "audio_capture_run")
	}
	sealed, err := r.protect(stored)
	if err != nil {
		return Delta{}, err
	}
	at := func(v float64) time.Time { return r.b.Origin.Add(time.Duration(v * 1e9)).Round(time.Microsecond) }
	end := at(fresh.End)
	patch := row{"transcript_segments": sealed, "has_content": true, "recorded_start": at(t.lines[0].Start), "recorded_end": end, "last_speech_at": end,
		"last_activity_at": end, "finished_at": r.wall.Now().UTC(), "recording_speaker_scopes": []string{fresh.Scope},
		"home_source_version": newID(), "home_content_invalidated": true, "capture_evidence": row{"capability": "unknown", "coverage": "unknown", "version": 1, "reason": "missing_source_position", "origin": "live"}}
	if len(delta.Removed) > 0 {
		patch["live_transcript_replay_receipt"], err = r.protect(t.prior)
		if err != nil {
			return Delta{}, err
		}
	}
	if t.lines[0].Scope != fresh.Scope {
		scopes := []string{t.lines[0].Scope, fresh.Scope}
		slices.Sort(scopes)
		patch["recording_speaker_scopes"], patch["home_append_only"] = scopes, true
	}
	if err = r.browserWrite(ctx, func(tx *docstore.Tx, _, conv docstore.Ref) error {
		if e := tx.Update(conv, patch); e != nil {
			return e
		}
		return r.b.dirtyHome(tx)
	}); err != nil {
		return Delta{}, err
	}
	if len(delta.Removed) > 0 {
		c.receipt, c.sealedReceipt = t.prior, patch["live_transcript_replay_receipt"]
	}
	c.commits++
	c.lines, c.sealed, r.tail = t.lines, sealed, next
	return delta, nil
}

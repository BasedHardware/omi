package batchconv

import (
	"cmp"
	"encoding/json"
	"errors"
	"iter"
	"math"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Which conversations that still exist keep late sound of a deleted time from being hidden (deleted_speech.go).

const (
	// nearTranscripts is how many conversations around a deletion are read whole.
	nearTranscripts = 24
	// A line and a deletion that name the same moment can differ by this much.
	lineRounding = 1.0
)

// readLines reads what the conversations that reach into deleted time show. The time of a conversation alone does not
// tell that: it can begin with hidden sound, and it can go on after a pause that was deleted.
func (s SessionWriter) readLines(tx *docstore.Tx, uid string, first, last float64, r *deletedReader) error {
	slices.SortStableFunc(r.rows, func(a, b timedMark) int { return cmp.Compare(a.start, b.start) })
	reads := 0
	for _, mark := range r.marks {
		if !hides(mark) || !mark.meets(first, last) {
			continue
		}
		for row := range r.reaching(mark) {
			if row.read || reads == nearTranscripts {
				continue
			}
			reads++
			if err := s.readTranscript(tx, uid, row); err != nil {
				return err
			}
		}
	}
	return nil
}

// reaching yields the conversations that still exist and reach into the time of a deletion, in the order of their
// starts. If its end is unknown, it is where the device's next conversation begins (longestEnd). Where that is, is known
// once the caller has read the conversation it got.
func (r *deletedReader) reaching(mark timedMark) iter.Seq[*timedMark] {
	spans, from := r.spans(mark)
	open := len(spans) == 0
	if open {
		spans = []timeSpan{{mark.start, mark.start + longestEpisode}}
	}
	return func(yield func(*timedMark) bool) {
		next := map[string]float64{} // By device.
		for i := range r.rows {
			row := &r.rows[i]
			limit, found := next[row.device]
			if found && row.start >= limit || !row.lives() || otherDevice(row.device, from) || !slices.ContainsFunc(spans, row.overlaps) {
				continue
			}
			if !yield(row) {
				return
			}
			if begin := row.begin(); open && row.start > mark.start && (!found || begin < limit) {
				next[row.device] = begin
			}
		}
	}
}

func (m timedMark) overlaps(span timeSpan) bool { return span.start < m.end && m.start < span.end }

// readTranscript reads the time of each line. A transcript that cannot be read stays unknown.
func (s SessionWriter) readTranscript(tx *docstore.Tx, uid string, row *timedMark) error {
	ref, err := docstore.Doc("users", uid, "conversations", row.id)
	if err != nil {
		return err
	}
	var stored map[string]any
	if _, err = s.read(tx, "deleted_speech", ref, &stored); err != nil {
		return err
	}
	logical, _, err := s.readParts(tx, uid, row.id, stored)
	if err == nil {
		logical, err = decode(s.Codec, uid, logical)
	}
	if errors.Is(err, crypt.ErrUnreadable) {
		return nil
	}
	if err != nil {
		return err
	}
	row.read = true
	for _, raw := range value[[]any](logical, transcriptField) {
		line := asMap(raw)
		if start, end := seconds(line["start"]), seconds(line["end"]); start <= end {
			row.lines = append(row.lines, timeSpan{row.start + start, row.start + end})
		}
	}
	return nil
}

// neighbours returns when this device's conversations began, and those that still exist. A row without words yet is
// neither.
func (r *deletedReader) neighbours(device string) (begins []float64, living []timedMark) {
	for _, mark := range r.marks {
		if byAPerson(mark) && !otherDevice(mark.device, device) {
			begins = append(begins, mark.start)
		}
	}
	for _, row := range r.rows {
		if !row.speaks() || otherDevice(row.device, device) {
			continue
		}
		begins = append(begins, row.begin())
		if row.lives() {
			living = append(living, row)
		}
	}
	return begins, living
}

// speaks tells a conversation that has or had words from a recording and from a row that waits for its first ones.
func (m timedMark) speaks() bool {
	return !truthy(m.fields["recording"]) && m.fields["has_content"] != false && !math.IsNaN(m.start)
}

func (m timedMark) lives() bool {
	return m.speaks() && !truthy(m.fields["deleted"]) && !truthy(m.fields["discarded"]) && !merged(m.fields) && !math.IsNaN(m.end)
}

// shown is the time from the first line of a conversation to its last one.
func (m timedMark) shown() (timeSpan, bool) {
	all := timeSpan{math.Inf(1), math.Inf(-1)}
	for _, line := range m.lines {
		all = timeSpan{min(all.start, line.start), max(all.end, line.end)}
	}
	return all, len(m.lines) > 0
}

// begin is when the first line of a conversation begins, if it is known.
func (m timedMark) begin() float64 {
	if shown, known := m.shown(); known {
		return shown.start
	}
	return m.start
}

// keeps returns the time in which a conversation that still exists keeps new words from being hidden by a deletion of
// these spans. One that shows a line of the deleted time was not deleted with it, so it keeps all of its own time. One
// that only reaches over the deleted time keeps what it shows on both sides.
func (m timedMark) keeps(deleted []timeSpan) []timeSpan {
	if !m.read || slices.ContainsFunc(m.lines, func(line timeSpan) bool { return slices.ContainsFunc(deleted, line.liesIn) }) {
		return []timeSpan{{m.start, m.end}}
	}
	if shown, known := m.shown(); known {
		return without([]timeSpan{shown}, deleted)
	}
	return nil
}

// liesIn tells a line of that time from one that goes on past it or stands beside it.
func (s timeSpan) liesIn(other timeSpan) bool {
	middle := (s.start + s.end) / 2
	return other.start <= middle && middle <= other.end && other.start-lineRounding <= s.start && s.end <= other.end+lineRounding
}

// seconds reads a line's time, which is a json.Number in a compressed transcript.
func seconds(raw any) float64 {
	switch v := raw.(type) {
	case float64:
		return v
	case int64:
		return float64(v)
	case json.Number:
		if at, err := v.Float64(); err == nil {
			return at
		}
	}
	return math.NaN()
}

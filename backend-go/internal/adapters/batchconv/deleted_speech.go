package batchconv

import (
	"context"
	"encoding/json"
	"math"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	// longestEpisode and clockMargin are config/recorded_time_tolerances.py's MAX_EPISODE_SECONDS and
	// RECORDING_START_SKEW_SECONDS.
	longestEpisode = 4 * 60 * 60.0
	clockMargin    = 5.0
	// A conversation is created when it starts, or up to about half an hour later.
	creationLag     = 3600.0
	deletedMarkPage = 500
	nearRowPage     = 256
)

type timeSpan struct{ start, end float64 }

// deletedTime is time the person deleted, and time that a deleted conversation of unknown end may reach.
type deletedTime struct {
	known, possible []timeSpan
	exact           []timeSpan // Of the known time, without the clock margin.
	at              time.Time  // The last of the deletions behind it.
	by              []string
}

// timedMark is a deletion mark or a conversation with the times this rule compares.
type timedMark struct {
	id, device string
	start, end float64 // NaN when absent
	fields     map[string]any
	lines      []timeSpan // What a conversation that still exists shows.
	read       bool       // Whether lines is known.
}

// deletedReader answers what one session's owner deleted while it was recorded.
type deletedReader struct {
	marks []timedMark
	rows  []timedMark
	full  bool // more conversations than one page: some that still exist may be missing
	days  map[string][]timedMark
}

// deletedWhile reads what the owner deleted around this upload. Sound can become text long after
// it was recorded: it waits in a queue, or a phone sends a lost file days later. Then only its time
// tells that a person deleted it. When nothing near was deleted this is one empty query.
func (s SessionWriter) deletedWhile(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) (*deletedReader, error) {
	if kind, _ := row.Kind.Normalize(); kind != session.ExternalUpload || row.Metadata.UntrustedCapture || len(chunks) == 0 {
		return &deletedReader{}, nil
	}
	first, last := math.Inf(1), math.Inf(-1)
	for _, c := range chunks {
		first, last = min(first, c.CaptureStart), max(last, c.CaptureEnd)
	}
	var reader *deletedReader
	err := s.Docs.FencedRead(ctx, a, row.UID, func(tx *docstore.Tx) error {
		var readErr error
		reader, readErr = s.readDeleted(tx, row.UID, first, last)
		return readErr
	})
	return reader, err
}

// Opened reports that an operator has let the late sound of one of these deletions be shown
// (backend/utils/support/late_sound.py). When none is named or the mark of one is gone, it answers
// docstore.ErrDeletionMarkGone, also when another one is open: a publication could not see the one that is gone, and
// would show what it had hidden.
func (s SessionWriter) Opened(ctx context.Context, a queue.Admitting, uid string, deletions []string) (opened bool, err error) {
	err = s.Docs.FencedRead(ctx, a, uid, func(tx *docstore.Tx) error {
		opened = false
		gone := len(deletions) == 0
		for _, id := range deletions {
			ref, refErr := docstore.Doc("users", uid, "deleted_conversations", id)
			if refErr != nil {
				return refErr
			}
			var mark map[string]any
			found, readErr := s.read(tx, "deleted_speech", ref, &mark)
			if readErr != nil {
				return readErr
			}
			opened = opened || mark["late_sound_shown_at"] != nil
			gone = gone || !found
		}
		if gone {
			opened = false
			return docstore.ErrDeletionMarkGone
		}
		return nil
	})
	return opened, err
}

// Deleted reports that the person certainly deleted all of this chunk's time.
func (s SessionWriter) Deleted(ctx context.Context, a queue.Admitting, c session.Chunk) (bool, error) {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return false, session.ErrInvalid
	}
	reader, err := s.deletedWhile(ctx, a, session.Session{UID: c.UID, ID: c.SessionID, Kind: c.Kind, Metadata: meta}, []session.Chunk{c})
	if err != nil {
		return false, err
	}
	gone := reader.at(meta.ClientDeviceID, c.CaptureStart, c.CaptureEnd)
	return len(without([]timeSpan{{c.CaptureStart, c.CaptureEnd}}, gone.known)) == 0, nil
}

func (s SessionWriter) readDeleted(tx *docstore.Tx, uid string, first, last float64) (*deletedReader, error) {
	const path = "deleted_speech"
	s.count(path, "read", 1) // The owner fence.
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	marks, err := s.scan(tx, path, user, docstore.GroupScan{Collection: "deleted_conversations", Limit: deletedMarkPage,
		Filters: []docstore.Filter{
			{Field: "created_at", Operator: ">=", Value: partTime(first - longestEpisode)},
			{Field: "created_at", Operator: "<=", Value: partTime(last + creationLag)},
		},
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		Fields: []string{"created_at", "started_at", "finished_at", "deleted_at", "client_device_id",
			"client_session_id", "has_merged_sources", "legal_hold_deferred", "late_sound_shown_at"}})
	if err != nil {
		return nil, err
	}
	r := &deletedReader{days: map[string][]timedMark{}}
	from := math.Inf(1)
	for _, found := range marks {
		mark := timed(found.Fields, relativeDocument(found.Path))
		if math.IsNaN(mark.start) {
			mark.start = epoch(found.Fields["created_at"])
		}
		r.marks = append(r.marks, mark)
		if hides(mark) && mark.meets(first, last) {
			from = min(from, mark.start)
		}
	}
	if math.IsInf(from, 1) {
		return &deletedReader{}, nil
	}
	rows, err := s.scan(tx, path, user, docstore.GroupScan{Collection: "conversations", Limit: nearRowPage,
		Filters: []docstore.Filter{
			{Field: "finished_at", Operator: ">=", Value: partTime(from - clockMargin)},
			{Field: "started_at", Operator: "<=", Value: partTime(last)},
		},
		// The index of date-filtered conversation reads.
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}, {Field: "finished_at", Descending: true},
			{Field: "started_at", Descending: true}},
		DocumentIDDescending: true,
		Fields: []string{"created_at", "started_at", "finished_at", "client_device_id", "deleted", "discarded",
			mergedInto, "recording", "has_content", "deleted_spans", "send_blocked_spans", "v3_recording_ids"}})
	if err != nil {
		return nil, err
	}
	r.full = len(rows) >= nearRowPage
	for _, found := range rows {
		r.rows = append(r.rows, timed(found.Fields, relativeConversation(found.Path)))
	}
	if r.full {
		return r, nil // Nothing is hidden then (at).
	}
	if err = s.readDays(tx, uid, r); err != nil {
		return nil, err
	}
	return r, s.readLines(tx, uid, first, last, r)
}

// readDays reads the day list of phone recordings for each mark whose end nothing else has. A
// deletion does not clear that list.
func (s SessionWriter) readDays(tx *docstore.Tx, uid string, r *deletedReader) error {
	for _, mark := range r.marks {
		if !hides(mark) || slices.ContainsFunc(r.records(mark), func(m timedMark) bool { return !math.IsNaN(m.end) }) {
			continue
		}
		// A conversation's creation can trail its start by minutes, so the start may lie on the day before.
		for _, at := range []float64{mark.start - 1800, mark.start} {
			if err := s.readDay(tx, uid, partTime(at).UTC().Format(time.DateOnly), r); err != nil {
				return err
			}
		}
	}
	return nil
}

func (s SessionWriter) readDay(tx *docstore.Tx, uid, day string, r *deletedReader) error {
	if _, read := r.days[day]; read {
		return nil
	}
	ref, err := docstore.Doc("users", uid, "sync_assignment", day)
	if err != nil {
		return err
	}
	var list map[string]any
	if _, err = s.read(tx, "deleted_speech", ref, &list); err != nil {
		return err
	}
	r.days[day] = []timedMark{}
	for _, raw := range value[[]any](list, "entries") {
		if entry := asMap(raw); entry != nil {
			r.days[day] = append(r.days[day], timed(entry, value[string](entry, "id")))
		}
	}
	return nil
}

// at returns the deleted time that meets [first, last] on this device. Each chunk names its own.
func (r *deletedReader) at(device string, first, last float64) deletedTime {
	var found deletedTime
	if r == nil || r.full {
		return found // Never take away the words of a conversation that still exists.
	}
	begins, living := r.neighbours(device)
	for _, mark := range r.marks {
		if !hides(mark) || !mark.meets(first, last) {
			continue
		}
		hidden, same := r.deletedBy(mark, device, begins, living)
		if !same {
			continue
		}
		if at, ok := mark.fields["deleted_at"].(time.Time); ok && at.After(found.at) {
			found.at = at
		}
		found.by = append(found.by, mark.id)
		found.known = append(found.known, hidden.known...)
		found.exact = append(found.exact, hidden.exact...)
		found.possible = append(found.possible, hidden.possible...)
	}
	return found
}

// deletedBy returns the time that one deletion hides on this device.
func (r *deletedReader) deletedBy(mark timedMark, device string, begins []float64, living []timedMark) (hidden deletedTime, same bool) {
	spans, from := r.spans(mark)
	// With an end and no device it may be another recording: losing that is worse than an extra card.
	if otherDevice(from, device) || len(spans) > 0 && (from == "" || device == "") {
		return deletedTime{}, false
	}
	sure := len(spans) > 0 && !truthy(mark.fields["has_merged_sources"]) && !truthy(mark.fields["legal_hold_deferred"])
	if len(spans) == 0 {
		spans = []timeSpan{{mark.start, longestEnd(mark.start, begins)}}
	}
	var kept []timeSpan
	for _, row := range living {
		kept = append(kept, row.keeps(spans)...)
	}
	deletedAt := epoch(mark.fields["deleted_at"])
	wide := without(widened(spans, clockMargin, deletedAt), kept)
	if !sure {
		return deletedTime{possible: wide}, true
	}
	return deletedTime{known: wide, exact: without(widened(spans, 0, deletedAt), kept)}, true
}

// longestEnd is the last moment a conversation of unknown end can reach: it ended before the next one
// began, and no conversation is longer than longestEpisode.
func longestEnd(start float64, begins []float64) float64 {
	end := start + longestEpisode
	for _, begin := range begins {
		if begin > start {
			end = min(end, begin)
		}
	}
	return end
}

// widened adds a margin. Sound recorded after the deletion was not deleted.
func widened(spans []timeSpan, margin, deletedAt float64) []timeSpan {
	wide := make([]timeSpan, 0, len(spans))
	for _, span := range spans {
		span = timeSpan{span.start - margin, span.end + margin}
		if !math.IsNaN(deletedAt) {
			span.end = min(span.end, deletedAt)
		}
		wide = append(wide, span)
	}
	return wide
}

// records are the places that may still have a deleted conversation's end and device: its mark, its
// hidden row, and the cut in the recording it was made from. A cut that still waits for the erasure is in
// send_blocked_spans (backend/database/recording_cuts.py).
func (r *deletedReader) records(mark timedMark) []timedMark {
	found := []timedMark{mark}
	for _, row := range r.rows {
		if row.id == mark.id {
			found = append(found, row)
		}
	}
	for _, row := range r.rows {
		for _, raw := range slices.Concat(value[[]any](row.fields, "deleted_spans"), value[[]any](row.fields, "send_blocked_spans")) {
			if part := asMap(raw); part != nil && part["conversation_id"] == mark.id {
				found = append(found, timedMark{id: mark.id, device: row.device, start: epoch(part["start"]), end: epoch(part["end"])})
			}
		}
	}
	return found
}

// spans returns the deleted time and its device. No end anywhere: no spans.
func (r *deletedReader) spans(mark timedMark) (spans []timeSpan, device string) {
	sources := r.records(mark)
	if !slices.ContainsFunc(sources, func(m timedMark) bool { return !math.IsNaN(m.end) }) {
		sources = append(sources, r.listed(mark.id)...)
	}
	first, last := math.Inf(1), math.Inf(-1)
	for _, source := range sources {
		if device == "" {
			device = source.device
		}
		start := source.start
		if math.IsNaN(start) {
			start = mark.start
		}
		if start <= source.end {
			spans = append(spans, timeSpan{start, source.end})
			first, last = min(first, start), max(last, source.end)
		}
	}
	if len(spans) == 0 || device != "" {
		return spans, device
	}
	// A card cut from a recording names no device. The recording does, and so does its mark once it is cleared.
	for _, whole := range r.marks {
		if !byAPerson(whole) && whole.start <= first && last <= whole.end && whole.device != "" {
			return spans, whole.device
		}
	}
	return spans, ""
}

// listed is what the day lists of phone recordings say about one conversation.
func (r *deletedReader) listed(id string) []timedMark {
	var found []timedMark
	for _, entries := range r.days {
		for _, entry := range entries {
			if entry.id == id {
				found = append(found, entry)
			}
		}
	}
	return found
}

// byAPerson tells a person's own delete, which stores client_session_id, empty or not. The server
// also marks the empty sessions and the recordings it clears. Sound that comes late for an empty
// session was never deleted.
func byAPerson(mark timedMark) bool {
	_, person := mark.fields["client_session_id"]
	return person
}

// hides is a person's own delete, unless an operator let its late sound be shown
// (backend/utils/support/late_sound.py).
func hides(mark timedMark) bool { return byAPerson(mark) && mark.fields["late_sound_shown_at"] == nil }

func (m timedMark) meets(first, last float64) bool {
	end := m.end
	if math.IsNaN(end) {
		end = m.start + longestEpisode
	}
	return m.start-clockMargin < last && first < end+clockMargin
}

// otherDevice reports two different devices. One that is not named may be the same.
func otherDevice(a, b string) bool { return a != "" && b != "" && a != b }

func without(spans, cuts []timeSpan) []timeSpan {
	for _, cut := range cuts {
		var left []timeSpan
		for _, span := range spans {
			for _, piece := range []timeSpan{{span.start, min(span.end, cut.start)}, {max(span.start, cut.end), span.end}} {
				if piece.start < piece.end {
					left = append(left, piece)
				}
			}
		}
		spans = left
	}
	return spans
}

func timed(fields map[string]any, id string) timedMark {
	return timedMark{id: id, device: value[string](fields, "client_device_id"),
		start: epoch(fields["started_at"]), end: epoch(fields["finished_at"]), fields: fields}
}

func epoch(raw any) float64 {
	if at, ok := raw.(time.Time); ok && !at.IsZero() {
		return float64(at.UnixMicro()) / 1e6
	}
	return math.NaN()
}

func relativeDocument(path string) string { return path[strings.LastIndex(path, "/")+1:] }

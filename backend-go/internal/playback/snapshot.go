// Package playback resolves owner-scoped source files and constructs dense PCM timelines.
package playback

import (
	"cmp"
	"errors"
	"math"
	"slices"
	"strings"
	"time"
)

// Doc retains the exact stored number types and optional fields for Python fingerprints.
type Doc = map[string]any

// Errors distinguish late bytes from absent aliases and malformed persisted clocks.
var (
	ErrPending = errors.New("playback: piece not ready")
	ErrMissing = errors.New("playback: no playable samples")
	ErrInvalid = errors.New("playback: invalid media")
	ErrDeleted = errors.New("playback: unavailable owner")
)

// ID rejects path components and Redis key separators.
func ID(s string) bool {
	return s != "" && s != "." && s != ".." && !strings.ContainsAny(s, "/:\\\x00\r\n") && len(s) <= 512
}

// Text returns the stored string or empty for missing fields.
func Text(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

// Number accepts the numeric representations used in Firestore.
func Number(v any) (float64, bool) {
	switch n := v.(type) {
	case int64:
		return float64(n), true
	case float64:
		return n, !math.IsNaN(n) && !math.IsInf(n, 0)
	}
	return 0, false
}

// Rows validates maps instead of silently dropping malformed deletion spans.
func Rows(v any) ([]Doc, error) {
	if v == nil {
		return nil, nil
	}
	a, ok := v.([]any)
	if !ok {
		return nil, ErrInvalid
	}
	out := make([]Doc, 0, len(a))
	for _, r := range a {
		d, ok := r.(Doc)
		if !ok || d == nil {
			return nil, ErrInvalid
		}
		out = append(out, d)
	}
	return out, nil
}

// PairingReadFields is what Quarantined reads, for queries that name their fields.
func PairingReadFields() []string { return []string{"pre_pairing_quarantined", "home_hidden_reason"} }

// Quarantined matches models.pre_pairing_quarantine.is_pre_pairing_quarantined.
// Either marker alone excludes a conversation or recording from product reads.
func Quarantined(d Doc) bool {
	return d["pre_pairing_quarantined"] == true || d["home_hidden_reason"] == "pre_account_untrusted_capture"
}

// WithheldReadFields is what Withheld reads, for queries that name their fields.
func WithheldReadFields() []string {
	return append(PairingReadFields(), "hidden", "suppressed", "promotion")
}

// Withheld matches models.pre_pairing_quarantine.is_withheld: a stored row is marked or hidden, on
// the row itself or, for a memory, under its promotion.
func Withheld(d Doc) bool {
	promotion, ok := d["promotion"].(Doc)
	if !ok {
		promotion = nil
	}
	return slices.ContainsFunc([]Doc{d, promotion}, func(part Doc) bool {
		return Quarantined(part) || part["hidden"] == true || part["suppressed"] == true
	})
}

// WithdrawalReadFields is what Withdrawn reads, for queries that name their fields. It is
// conversation_disclosure.WITHDRAWAL_FIELDS.
func WithdrawalReadFields() []string {
	return []string{
		"is_deleted", "v3_owner_deleted", "v3_recording_text_erased", "v3_text_erased",
		"v3_audio_erased", "v3_audio_purge_pending",
	}
}

// Withdrawn matches conversation_disclosure.withdrawn: the owner deleted this conversation or
// recording, or its text or audio is erased. A writer may store true or the time it happened,
// so a field counts by Python's truth value.
func Withdrawn(d Doc) bool {
	return slices.ContainsFunc(WithdrawalReadFields(), func(name string) bool { return stored(d[name]) })
}

func stored(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case []byte:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case Doc:
		return len(x) > 0
	case int:
		return x != 0
	case int64:
		return x != 0
	case float64:
		return x != 0
	}
	return true
}

// Active rejects locked, deleted, withdrawn or quarantined owners.
func Active(d Doc) bool {
	return d != nil && !Quarantined(d) && !Withdrawn(d) && (d["deleted"] == nil || d["deleted"] == false) && (d["is_locked"] == nil || d["is_locked"] == false)
}

// Resolve takes recordings from the owner's tenant snapshot only. Missing claims
// are absent pieces, never permission to play the owner's covering alias.
func Resolve(id string, owner, alias Doc, recordings map[string]Doc) (Doc, Doc) {
	if !Active(owner) || alias == nil {
		return nil, nil
	}
	rid := Text(alias["recording_id"])
	if rid == "" {
		if alias["recording_id"] != nil && alias["recording_id"] != "" {
			return nil, nil
		}
		return alias, owner
	}
	r := recordings[rid]
	// A recording's audio flag that is not plainly unset holds its audio back.
	if !Active(r) || (r["v3_audio_erased"] != nil && r["v3_audio_erased"] != false) ||
		(r["v3_audio_purge_pending"] != nil && r["v3_audio_purge_pending"] != false) {
		return nil, nil
	}
	claims, err := Rows(r["claims"])
	if err != nil || !slices.ContainsFunc(claims, func(c Doc) bool { return c["conversation_id"] == id }) {
		return nil, nil
	}
	files, err := Rows(r["audio_files"])
	if err != nil {
		return nil, nil
	}
	for _, f := range files {
		if f["id"] == sourceID(alias) {
			return f, r
		}
	}
	return nil, nil
}

func sourceID(a Doc) string { return cmp.Or(Text(a["recording_file_id"]), Text(a["id"])) }

// Interval is a half-open window measured in seconds on the recording clock.
type Interval struct{ Left, Right float64 }

// SubtractSpans preserves order for overlapping, nested and out-of-order cuts.
func SubtractSpans(start, end float64, deleted []Interval) []Interval {
	intervals := []Interval{{start, end}}
	for _, cut := range deleted {
		var next []Interval
		for _, w := range intervals {
			if w.Right <= cut.Left || w.Left >= cut.Right {
				next = append(next, w)
				continue
			}
			if w.Left < cut.Left {
				next = append(next, Interval{w.Left, cut.Left})
			}
			if w.Right > cut.Right {
				next = append(next, Interval{cut.Right, w.Right})
			}
		}
		intervals = next
	}
	return intervals
}

// Instant reads a Firestore datetime or an ISO timestamp.
func Instant(value any) (time.Time, bool) {
	if t, ok := value.(time.Time); ok {
		return t, !t.IsZero()
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05Z07:00", "2006-01-02 15:04:05"} {
		if t, err := time.Parse(layout, Text(value)); err == nil {
			return t, true
		}
	}
	return time.Time{}, false
}

// Timestamps returns the sorted capture keys without mutating the stored manifest.
func Timestamps(f Doc) ([]float64, error) {
	if f["chunk_timestamps"] == nil {
		return nil, nil
	}
	a, ok := f["chunk_timestamps"].([]any)
	if !ok || len(a) > 10000 {
		return nil, ErrInvalid
	}
	stamps := make([]float64, len(a))
	for i, v := range a {
		n, valid := Number(v)
		if !valid || n < 0 || n > 1e11 {
			return nil, ErrInvalid
		}
		stamps[i] = n
	}
	slices.Sort(stamps)
	return stamps, nil
}

func origin(file Doc, first float64) (time.Time, error) {
	if n, ok := Number(file["playback_start"]); ok {
		first = n
	} else if file["started_at"] != nil {
		t, valid := Instant(file["started_at"])
		if !valid {
			return time.Time{}, ErrInvalid
		}
		return t, nil
	}
	if first < 0 || first > 1e11 {
		return time.Time{}, ErrInvalid
	}
	sec, frac := math.Modf(first)
	return time.Unix(int64(sec), int64(math.RoundToEven(frac*1e6))*1000).UTC(), nil
}

// Part holds one resolved file. Windows is used only on v3 plans.
type Part struct {
	Recording   string
	File        Doc
	Base        time.Time
	Start, Wall float64
	Windows     []Interval
}

// Plan separates fingerprint order (document order) from rendering order.
type Plan struct {
	Parts    []Part
	Material Doc
	Scope    []any
	Pending  bool
}

func window(piece Doc) (float64, float64, error) {
	a, ok := Number(piece["start"])
	b, valid := Number(piece["end"])
	if !ok || !valid || a < 0 || b <= a || !ID(Text(piece["recording_id"])) || !ID(Text(piece["audio_file_id"])) {
		return 0, 0, ErrInvalid
	}
	return a, b, nil
}

func (p *Plan) add(card string, piece, source, recording Doc, started time.Time, ordinary [][2]time.Time) (Doc, error) {
	start, end, err := window(piece)
	if err != nil {
		return nil, err
	}
	entry := Doc{"piece": piece}
	if source == nil {
		return entry, nil
	}
	stamps, err := Timestamps(source)
	if err != nil {
		return nil, err
	}
	if len(stamps) == 0 {
		p.Pending = true
		entry["pending"] = true
		return entry, nil
	}
	base, err := origin(source, stamps[0])
	if err != nil {
		return nil, err
	}
	cuts, valid := RecordingCuts(recording, card)
	if !valid {
		// Python treats a malformed source clock as an absent piece.
		return entry, nil
	}
	deleted := make([]Interval, 0, len(cuts))
	for _, w := range cuts {
		deleted = append(deleted, Interval{w[0].Sub(base).Seconds(), w[1].Sub(base).Seconds()})
	}
	intervals := SubtractSpans(start, end, deleted)
	if ordinary != nil {
		intervals = clipTarget(intervals, base, ordinary)
	}
	pairs := make([]any, 0, len(intervals))
	for _, v := range intervals {
		var left, right any = v.Left, v.Right
		if v.Left == start {
			left = piece["start"]
		}
		if v.Right == end {
			right = piece["end"]
		}
		pairs = append(pairs, []any{left, right})
	}
	rid := Text(piece["recording_id"])
	entry["source"], entry["origin"], entry["intervals"], entry["recording_id"] = source, base, pairs, rid
	if len(intervals) > 0 {
		p.Parts = append(p.Parts, Part{rid, source, base, start, base.Sub(started).Seconds(), intervals})
	}
	return entry, nil
}

// Snapshot implements playback_snapshot and playback_piece_scope. A non-nil
// empty recording_pieces list never falls back to whole-file playback.
func Snapshot(id string, owner Doc, recordings map[string]Doc, ordinary [][2]time.Time) (Plan, error) {
	if !Active(owner) {
		return Plan{}, ErrDeleted
	}
	started, ok := Instant(owner["started_at"])
	if !ok {
		return Plan{}, ErrInvalid
	}
	aliases, err := Rows(owner["audio_files"])
	if err != nil {
		return Plan{}, err
	}
	pieces, err := Rows(owner["recording_pieces"])
	if err != nil {
		return Plan{}, err
	}
	p := Plan{Scope: []any{owner["started_at"], owner["recording_pieces"]}}
	mixed := Mixed(owner)
	if mixed && ordinary == nil {
		ordinary = [][2]time.Time{}
	}
	parts := make([]any, 0, len(pieces))
	for _, piece := range pieces {
		alias := pieceAlias(aliases, id, piece)
		source, r := Resolve(id, owner, alias, recordings)
		_, badAlias := alias["chunk_spans"].(string)
		_, badSource := source["chunk_spans"].(string)
		if badAlias || badSource {
			parts = append(parts, Doc{"piece": piece, "damaged": true})
			continue
		}
		var grant [][2]time.Time
		if mixed && piece["recording_id"] == id {
			grant = ordinary
		}
		entry, err := p.add(id, piece, source, r, started, grant)
		if err != nil {
			return Plan{}, err
		}
		parts = append(parts, entry)
	}
	p.Material = Doc{"format": "v3-window-pcm-v2", "origin": owner["started_at"], "parts": parts}
	slices.SortStableFunc(p.Parts, func(a, b Part) int {
		return cmp.Or(a.Base.Compare(b.Base), cmp.Compare(a.Start, b.Start), cmp.Compare(a.Recording, b.Recording))
	})
	return p, nil
}

// Mixed reports a typed manual merge which must prove every target-file window.
func Mixed(owner Doc) bool {
	ids, ok := owner["v3_recording_ids"].([]any)
	if owner["v3_recording_ids"] == nil || ok && len(ids) == 0 {
		return false
	}
	external, valid := owner["external_data"].(Doc)
	if !valid {
		return false
	}
	meta, valid := external["merge_metadata"].(Doc)
	if !valid {
		return false
	}
	details, valid := meta["source_details"].([]any)
	return valid && slices.ContainsFunc(details, func(raw any) bool {
		part, isPart := raw.(Doc)
		_, typed := part["speech"]
		return isPart && typed
	})
}

func clipTarget(intervals []Interval, base time.Time, ordinary [][2]time.Time) []Interval {
	var clipped []Interval
	for _, v := range intervals {
		for _, w := range ordinary {
			left, right := w[0].Sub(base).Seconds(), w[1].Sub(base).Seconds()
			if v.Left < right && v.Right > left {
				clipped = append(clipped, Interval{max(v.Left, left), min(v.Right, right)})
			}
		}
	}
	return clipped
}

func pieceAlias(aliases []Doc, id string, piece Doc) Doc {

	for _, a := range aliases {
		if cmp.Or(Text(a["recording_id"]), id) == piece["recording_id"] && sourceID(a) == piece["audio_file_id"] {
			return a
		}
	}
	return nil
}

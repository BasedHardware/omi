// Package disclosure decides what a conversation detail may still show after its owner deleted
// part of the recordings behind it (SCA-9191). A V3 card is a view over recordings; a recording
// names the cards that claim its time and the intervals deleted from it.
//
// Oracle (BasedHardware/omi backend, origin/main): utils/conversations/media_disclosure.py
// project_card(owner=True) and pairing_allows; database/conversation_disclosure.py
// project_intervals and transcript_fits_card; utils/conversations/pre_pairing_quarantine.py
// resolve_pairing_anchor.
//
// Python answers 404 both for a card it must hide and for a read that failed. Go keeps the two
// apart: ErrHidden is a decision over data that was read, and ErrUnread means nobody knows
// whether part of the card was deleted, so the request answers a retryable 503, never the text.
package disclosure

import (
	"errors"
	"fmt"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

var (
	// ErrHidden is project_card's None: the card has nothing it may show.
	ErrHidden = errors.New("disclosure: card hidden")
	// ErrUnread means a recording, a deletion marker or the owner's pairing could not be read.
	ErrUnread = errors.New("disclosure: deletion state unread")
	// ErrPairingUnknown means only Firebase Auth, which this read does not reach, dates the
	// account an untrusted capture has to be newer than.
	ErrPairingUnknown = errors.New("disclosure: account date unknown")
)

const (
	conversations = "conversations"
	markers       = "deleted_conversations"
	maxMergeHops  = 16

	// Marks a deletion leaves on the card beside it (database/conversation_disclosure.py CLEAN_OF and UNMARKED):
	// the deletions whose words are in none of its text, and when repeated deleted lines were said that a later
	// pass can bring back.
	cleanOf  = "v3_clean_of_deletions"
	unmarked = playback.Unmarked
)

// sourceFields is media_disclosure._SOURCE_FIELDS: a recording's transcript is never read here.
func sourceFields() []string {
	return []string{
		"id", "recording", "owner_uid", "deleted", "v3_audio_erased", "v3_audio_purge_pending",
		"v3_claims_transferred_to", "sync_merged_into", "sync_merged_from", "is_locked", "claims", "deleted_spans",
		"pre_pairing_quarantined", "home_hidden_reason", "capture_time_trust", "v3_derived", "manual_end",
		"client_device_id", "device_key", "capture_device_key", "started_at", "finished_at",
		"early_recording_opened",
	}
}

// Reader is the owner's request snapshot; docstore.TenantReadTx implements it. The recordings
// and markers are read in the snapshot the card was read in, so a deletion is never half seen.
type Reader interface {
	HoldClear() (bool, error)
	Get(path []string, dst any) (bool, error)
	GetMany(collection string, ids []string) ([]docstore.Snapshot, error)
	GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error)
}

// Cards answers for one owner within one snapshot.
type Cards struct {
	// Hidden counts withheld merge parts by fixed reason.
	Hidden  func(reason string, count int)
	read    Reader
	owner   string
	sources map[string]source
	user    map[string]any // the owner's document, once read
}

// source is a stored recording (nil fields: none) and whether its own deletion marker exists.
type source struct {
	fields   map[string]any
	marked   bool
	redirect string
}

// New returns the owner's disclosure rules over one snapshot.
func New(read Reader, owner string) *Cards {
	return &Cards{read: read, owner: owner, sources: map[string]source{}}
}

// Allowed is media_disclosure.is_visible without the deletion marker, which the detail read
// checks with the row: audio being erased, or a capture from before the owner's pairing, hides
// the row.
func (c *Cards) Allowed(fields map[string]any) (bool, error) {
	if truthy(fields["deleted"]) || truthy(fields["v3_audio_erased"]) || truthy(fields["v3_audio_purge_pending"]) {
		return false, nil
	}
	return c.pairingAllows(fields)
}

// Project is project_card(owner=True) over a prepared row. It answers the row itself when all of
// it is still the owner's to see, a reduced row (reduced is true) when part of it was deleted or
// cannot be verified, and ErrHidden when nothing is left. A reduced row is output only: nothing
// stored about the whole card may be added to it.
func (c *Cards) Project(row readmodel.Row) (readmodel.Row, bool, error) {
	return c.project(row, true)
}

// ProjectShared is the single-card projection for links and exports. Neither gets
// the owner's neighbour claims or legacy fallback on uncertain recordings.
// Nothing calls it yet. Python also gives a stranger nothing of a card that a deleted
// conversation was merged into (media_disclosure._merge_kept): a caller needs that too.
func (c *Cards) ProjectShared(row readmodel.Row) (readmodel.Row, bool, error) {
	return c.project(row, false)
}

func (c *Cards) project(row readmodel.Row, owner bool) (readmodel.Row, bool, error) {
	raw := row["v3_recording_ids"]
	list, isList := raw.([]any)
	if raw == nil || isList && len(list) == 0 {
		return unrecorded(row, owner)
	}
	cid, _ := validID(row["id"])
	ids := make([]string, 0, len(list))
	for _, item := range list {
		id, ok := validID(item)
		if !ok || id == cid {
			return nil, false, ErrHidden
		}
		if !slices.Contains(ids, id) {
			ids = append(ids, id)
		}
	}
	if len(ids) == 0 {
		return nil, false, ErrHidden // not a list
	}
	return c.projectRecordings(row, cid, ids, owner)
}

func (c *Cards) projectRecordings(row readmodel.Row, cid string, ids []string, owner bool) (readmodel.Row, bool, error) {
	merge := as[map[string]any](row["external_data"])["merge_metadata"]
	if truthy(merge) && truthy(row["deleted"]) {
		return nil, false, ErrHidden
	}
	claims, err := c.gather(cid, ids, row, owner)
	if err != nil {
		return nil, false, err
	}
	if metadata := as[map[string]any](merge); len(metadata) > 0 {
		if partErr := c.ordinary(row, metadata, claims); partErr != nil {
			return nil, false, partErr
		}
	}
	claims.removed = append(claims.removed, claims.unavailable...)
	if claims.uncertain {
		if !owner {
			return nil, false, ErrHidden
		}
		card, textErr := claims.ownerText(row)
		return card, true, textErr
	}
	claims.allowed = append(claims.allowed, claims.shared...)
	return claims.project(row, owner)
}

// unrecorded is project_card over a card without recordings. It is its own authority: only the lines it names itself are
// taken from it. An id needs no clock for that.
func unrecorded(row readmodel.Row, owner bool) (readmodel.Row, bool, error) {
	var own claims
	own.leaveOut(row[unmarked])
	rest, named := own.without(row)
	switch {
	case len(own.removed) == 0 && !named:
		return row, false, nil
	case len(own.removed) == 0:
		card, err := shorter(row, as[[]any](rest["transcript_segments"]))
		if at, dated := instant(row["updated_at"]); err == nil && dated {
			card["updated_at"] = at
		}
		return card, true, err
	}
	card, err := interval(row["started_at"], row["finished_at"])
	if err != nil {
		return nil, false, err
	}
	if !named && !slices.ContainsFunc(own.removed, func(w window) bool { return reaches(row, card, w, true) }) {
		return row, false, nil
	}
	own.allowed = []window{card}
	return own.project(row, owner)
}

// gather reads the card's recordings, then the deletion marker of every other card that claims
// part of one.
func (c *Cards) gather(cid string, ids []string, row readmodel.Row, owner bool) (*claims, error) {
	if err := c.load(ids); err != nil {
		return nil, err
	}
	out := &claims{others: map[string][]map[string]any{}, cleanOf: as[[]any](row[cleanOf])}
	for _, id := range ids {
		src, blocked, err := c.resolve(id)
		if err != nil {
			return nil, err
		}
		if err := out.add(cid, src, blocked, c.sources[id].marked); err != nil {
			return nil, err
		}
	}
	out.leaveOut(row[unmarked])
	if len(out.others) == 0 {
		return out, nil
	}
	others := slices.Sorted(maps.Keys(out.others))
	found, err := c.read.GetMany(markers, others)
	if err != nil {
		return nil, unread(err)
	}
	for i, id := range others {
		if found[i].Exists {
			out.observe(found[i].UpdateTime)
		}
		if err := out.neighbour(out.others[id], found[i].Exists, owner); err != nil {
			return nil, err
		}
	}
	return out, nil
}

// load reads recordings and their deletion markers, as media_disclosure._load.
func (c *Cards) load(ids []string) error {
	rows, err := c.read.GetMasked(conversations, ids, sourceFields())
	if err != nil {
		return unread(err)
	}
	marked, err := c.read.GetMany(markers, ids)
	if err != nil {
		return unread(err)
	}
	for i, id := range ids {
		src := source{marked: marked[i].Exists}
		if rows[i].Exists {
			if src.fields = maps.Clone(rows[i].Fields); src.fields == nil {
				src.fields = map[string]any{}
			}
			// _load uses the snapshot time of the resolved recording, never its stored clock.
			src.fields["updated_at"] = rows[i].UpdateTime
		}
		c.sources[id] = src
	}
	return nil
}

// resolve is _resolve_source: the live recording id stands for, following only the owner's merges
// with reciprocal lineage, and whether that recording may no longer be shown. Nil fields without
// an error mean the recording is gone without a trace.
func (c *Cards) resolve(id string) (fields map[string]any, blocked bool, err error) {
	seen := map[string]bool{}
	fields, blocked, err = c.recording(id)
	for err == nil && truthy(fields["sync_merged_into"]) {
		next, ok := mergedInto(fields)
		seen[id] = true
		if !ok || blocked || seen[next] || len(seen) == maxMergeHops {
			return nil, false, ErrHidden
		}
		id = next
		if fields, blocked, err = c.recording(id); err == nil && fields == nil {
			err = ErrHidden // merged into nothing
		}
	}
	if err != nil || fields == nil {
		return nil, false, err
	}
	if fields["recording"] != true || len(seen) > 0 && (blocked || !survives(fields, seen)) {
		return nil, false, ErrHidden
	}
	return fields, blocked || truthy(fields["deleted"]) || truthy(fields["v3_claims_transferred_to"]), nil
}

// recording is one stored recording of the owner's and whether its audio is withheld from them;
// nil fields are a document that does not exist and was not deleted by its owner.
func (c *Cards) recording(id string) (fields map[string]any, blocked bool, err error) {
	if _, read := c.sources[id]; !read {
		err = c.load([]string{id})
	}
	src := c.sources[id]
	if err != nil || src.fields == nil && !src.marked {
		return nil, false, err
	}
	if src.fields == nil || field(src.fields, "id", id) != any(id) || field(src.fields, "owner_uid", c.owner) != any(c.owner) {
		return nil, false, ErrHidden
	}
	if src.marked || truthy(src.fields["v3_audio_erased"]) || truthy(src.fields["v3_audio_purge_pending"]) || truthy(src.fields["is_locked"]) {
		return src.fields, true, nil
	}
	allowed, err := c.pairingAllows(src.fields)
	return src.fields, !allowed, err
}

// mergedInto is the recording an absorbed one handed everything to. One that still holds deleted
// time, or gave its claims elsewhere, vouches for nothing.
func mergedInto(fields map[string]any) (string, bool) {
	next, ok := validID(fields["sync_merged_into"])
	return next, ok && truthy(fields["deleted"]) && !truthy(fields["deleted_spans"]) &&
		field(fields, "v3_claims_transferred_to", next) == any(next)
}

// survives reports a merge survivor whose lineage names every recording merged into it.
func survives(fields map[string]any, seen map[string]bool) bool {
	lineage, ok := fields["sync_merged_from"].([]any)
	if !ok || truthy(fields["deleted"]) {
		return false
	}
	named := map[string]bool{}
	for _, item := range lineage {
		id, ok := validID(item)
		if !ok {
			return false
		}
		if seen[id] {
			named[id] = true
		}
	}
	return len(named) == len(seen)
}

func unread(err error) error {
	if errors.Is(err, docstore.ErrPath) {
		return ErrHidden // an id that names no document, as Python's rejected lookup
	}
	return fmt.Errorf("%w: %w", ErrUnread, err)
}

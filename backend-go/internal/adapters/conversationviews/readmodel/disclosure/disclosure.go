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
)

// sourceFields is media_disclosure._SOURCE_FIELDS: a recording's transcript is never read here.
func sourceFields() []string {
	return append(playback.WithdrawalReadFields(),
		"id", "recording", "owner_uid", "deleted", "v3_pending", "v3_recording_ids", "send_blocked_spans",
		"v3_claims_transferred_to", "sync_merged_into", "sync_merged_from", "is_locked", "claims", "deleted_spans",
		"pre_pairing_quarantined", "home_hidden_reason", "capture_time_trust", "v3_derived", "manual_end",
		"client_device_id", "device_key", "capture_device_key", "started_at", "finished_at",
		"early_recording_opened",
	)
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
	photoCuts           map[string][]window
	copyCuts            map[string]readmodel.Row
	holdRead, held      bool
	origins             map[string]source
	ownerPage           bool
	allowClaimedSources bool
	read                Reader
	owner               string
	sources             map[string]source
	removed             map[string]bool // cards of ReviewLines that lose time to a removed recording
	user                map[string]any  // the owner's document, once read
}

// source is a stored recording (nil fields: none) and whether its own deletion marker exists.
type source struct {
	fields   map[string]any
	redirect string
	marked   bool
}

// New returns the owner's disclosure rules over one snapshot.
func New(read Reader, owner string) *Cards {
	return &Cards{origins: map[string]source{}, read: read, owner: owner, sources: map[string]source{}, removed: map[string]bool{}}
}

// WithClaimedSources opts detail and public links into visible sources.
// The reader shares the same snapshot, but validates each card's own claim.
func (c *Cards) WithClaimedSources() *Cards {
	reader := *c
	reader.allowClaimedSources = true
	return &reader
}

// OwnerPage applies visible_cards(owner=True). The card carries the plan
// decision, and its recordings are shared by the rows in this batch.
func OwnerPage(read Reader, owner string) *Cards {
	c := New(read, owner)
	c.ownerPage = true
	return c
}

// Allowed is media_disclosure.is_visible without the deletion marker, which the detail read
// checks with the row: a withdrawn conversation, or a capture from before the owner's pairing, hides
// the row.
func (c *Cards) Allowed(fields map[string]any) (bool, error) {
	if truthy(fields["deleted"]) || playback.Withdrawn(fields) {
		return false, nil
	}
	return c.PairingAllows(fields)
}

// Project is project_card(owner=True) over a prepared row. It answers the row itself when all of
// it is still the owner's to see, a reduced row (reduced is true) when part of it was deleted or
// cannot be verified, and ErrHidden when nothing is left. A reduced row is output only: nothing
// stored about the whole card may be added to it.
func (c *Cards) Project(row readmodel.Row) (card readmodel.Row, reduced bool, err error) {
	return c.project(row, true, nil)
}

// Shared requires reciprocal claims. A visitor cannot see the owner's fallback
// text when a source is missing, or borrow time from another live card.
func (c *Cards) Shared(row readmodel.Row) (readmodel.Row, error) {
	card, _, err := c.project(row, false, nil)
	return card, err
}

// ProjectListed asks for decoded lines when a source has unavailable time.
// The caller loads them from the same snapshot as the masked card.
func (c *Cards) ProjectListed(row readmodel.Row, load func() ([]any, error)) (readmodel.Row, error) {
	card, _, err := c.project(row, true, load)
	return card, err
}

func (c *Cards) project(row readmodel.Row, owner bool, load func() ([]any, error)) (readmodel.Row, bool, error) {
	if playback.Withdrawn(row) {
		return nil, false, ErrHidden
	}
	raw := row["v3_recording_ids"]
	list, isList := raw.([]any)
	if raw == nil || isList && len(list) == 0 {
		return c.standalone(row, owner, load)
	}
	cid, _ := validID(row["id"])
	ids := recordingIDs(cid, list)
	if len(ids) == 0 {
		return nil, false, ErrHidden
	}
	mixed := Mixed(row)
	var claims *claims
	var err error
	if mixed {
		claims, err = c.mixedClaims(row, owner)
	} else {
		claims, err = c.gather(cid, ids, owner, nil)
	}
	if err != nil {
		return nil, false, err
	}
	if load != nil && claims.withheld && len(claims.allowed) == 0 {
		c.removed[cid] = true
		return nil, false, ErrHidden
	}
	// A line can extend beyond the card's timestamps.
	if load != nil && (mixed || len(claims.removed) > 0) {
		lines, loadErr := load()
		if loadErr != nil {
			return nil, false, loadErr
		}
		row = maps.Clone(row)
		row["transcript_segments"] = lines
	}
	if mixed {
		if err := c.copyEvidence(row); err != nil {
			return nil, false, err
		}
	}
	if !mixed && c.ownerPage && claims.clear(row) {
		return row, false, nil
	}
	c.removed[cid] = len(claims.removed) > 0
	return claims.present(row, owner, mixed)
}

func recordingIDs(cid string, list []any) []string {
	ids := make([]string, 0, len(list))
	for _, item := range list {
		id, ok := validID(item)
		if !ok || id == cid {
			return nil
		}
		if !slices.Contains(ids, id) {
			ids = append(ids, id)
		}
	}
	return ids
}

// An owner page keeps the entire card if no unavailable time reaches it.
func (c *claims) clear(row readmodel.Row) bool {
	if c.withheld {
		return false
	}
	card, ok := bounds(row)
	return len(c.removed) == 0 || ok && !slices.ContainsFunc(c.removed, func(w window) bool { return reaches(row, card, w) })
}

// gather reads the card's recordings, then the deletion marker of every other card that claims
// part of one.
func (c *Cards) gather(cid string, ids []string, owner bool, mixed readmodel.Row) (*claims, error) {
	if err := c.load(ids); err != nil {
		return nil, err
	}
	out := &claims{others: map[string][]map[string]any{}}
	if mixed != nil {
		if err := out.localClaims(mixed); err != nil {
			return nil, err
		}
	}
	for _, id := range ids {
		src, blocked, err := c.resolve(id, cid)
		if err != nil {
			return nil, err
		}
		if err := out.add(cid, src, blocked || mixed != nil && truthy(src["v3_pending"]), mixed != nil); err != nil {
			return nil, err
		}
	}
	if len(out.others) == 0 {
		return out, nil
	}
	return c.neighbours(out, owner, mixed != nil)
}

func (c *Cards) neighbours(out *claims, owner, mixed bool) (*claims, error) {
	others := slices.Sorted(maps.Keys(out.others))
	found, err := c.read.GetMany(markers, others)
	if err != nil {
		return nil, unread(err)
	}
	if len(found) != len(others) {
		return nil, ErrUnread
	}
	for i, id := range others {
		if found[i].Exists {
			out.observe(found[i].UpdateTime)
		}
		if !owner && !found[i].Exists {
			out.elsewhere = append(out.elsewhere, out.others[id]...)
			continue
		}
		if mixed && !found[i].Exists {
			continue
		}
		if err := out.neighbour(out.others[id], found[i].Exists); err != nil {
			return nil, err
		}
	}
	return out, nil
}

// load reads recordings and their deletion markers, as media_disclosure._load.
func (c *Cards) load(ids []string) error {
	ids = slices.DeleteFunc(slices.Clone(ids), func(id string) bool { _, ok := c.sources[id]; return ok })
	if len(ids) == 0 {
		return nil
	}
	rows, err := c.read.GetMasked(conversations, ids, sourceFields())
	if err != nil {
		return unread(err)
	}
	marked, err := c.read.GetMany(markers, ids)
	if err != nil {
		return unread(err)
	}
	if len(rows) != len(ids) || len(marked) != len(ids) {
		return ErrUnread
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
func (c *Cards) resolve(id, cid string) (fields map[string]any, blocked bool, err error) {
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
	if len(seen) > 0 && (blocked || !survives(fields, seen)) {
		return nil, false, ErrHidden
	}
	blocked = blocked || truthy(fields["deleted"]) || truthy(fields["v3_claims_transferred_to"])
	if fields["recording"] != true {
		if !c.allowClaimedSources || blocked || !slices.ContainsFunc(as[[]any](fields["claims"]), func(v any) bool {
			return as[map[string]any](v)["conversation_id"] == cid
		}) {
			return nil, false, ErrHidden
		}
	}
	return fields, blocked, nil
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
	if src.marked || playback.Withdrawn(src.fields) || !c.ownerPage && truthy(src.fields["is_locked"]) {
		return src.fields, true, nil
	}
	allowed, err := c.PairingAllows(src.fields)
	return src.fields, !allowed, err
}

// mergedInto is the recording an absorbed one handed everything to. One that still holds deleted
// time, or gave its claims elsewhere, vouches for nothing.
func mergedInto(fields map[string]any) (string, bool) {
	next, ok := validID(fields["sync_merged_into"])
	return next, ok && truthy(fields["deleted"]) && !truthy(fields["deleted_spans"]) && !truthy(fields["send_blocked_spans"]) &&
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

// ReviewFields includes sourceFields because a card named by one change
// can itself be the recording of another change on the page.
func ReviewFields() []string {
	return append(sourceFields(), "external_data.merge_metadata", "merge_target_job_id", "transcript_segments", "transcript_segments_compressed", "data_protection_level")
}

// Review keeps the reduction decision as well as the lazily selected lines.
func (c *Cards) Review(row readmodel.Row, load func() ([]any, error)) (readmodel.Row, bool, error) {
	return c.project(row, true, load)
}

// Removed reports whether a removed recording, or a removed part of one, reaches a reviewed card.
func (c *Cards) Removed(id string) bool { return c.removed[id] }

// PrepareReview batches the recording lookups across a journal page. The
// reader caches marker answers, including those for neighbouring claims.
func (c *Cards) PrepareReview(rows map[string]docstore.Snapshot) error {
	pending := map[string]bool{}
	for id, row := range rows {
		src := source{}
		if row.Fields != nil {
			src.fields = maps.Clone(row.Fields)
			src.fields["updated_at"] = row.UpdateTime
		}
		c.sources[id] = src
		for _, v := range as[[]any](row.Fields["v3_recording_ids"]) {
			if rid, ok := validID(v); ok && rid != id {
				pending[rid] = true
			}
		}
	}
	neighbours := map[string]bool{}
	for range maxMergeHops {
		if len(pending) == 0 {
			break
		}
		if err := c.load(slices.Sorted(maps.Keys(pending))); err != nil {
			return err
		}
		pending = c.reviewDependencies(pending, neighbours)
	}
	if len(neighbours) > 0 {
		if _, err := c.read.GetMany(markers, slices.Sorted(maps.Keys(neighbours))); err != nil {
			return unread(err)
		}
	}
	return nil
}

func (c *Cards) reviewDependencies(pending, neighbours map[string]bool) map[string]bool {
	next := map[string]bool{}
	for rid := range pending {
		src := c.sources[rid]
		if to, ok := mergedInto(src.fields); ok && !src.marked {
			if _, read := c.sources[to]; !read {
				next[to] = true
			}
			continue
		}
		for _, v := range as[[]any](src.fields["claims"]) {
			if id, ok := validID(as[map[string]any](v)["conversation_id"]); ok {
				neighbours[id] = true
			}
		}
	}
	return next
}

func (c *claims) present(row readmodel.Row, owner, mixed bool) (readmodel.Row, bool, error) {
	if c.uncertain {
		if !owner {
			return nil, false, ErrHidden
		}
		card, err := c.ownerText(row)
		return card, true, err
	}
	card, reduced, err := c.project(row)
	if mixed && owner && reduced && err == nil && c.clear(row) {
		restoreSpeakers(card, row)
	}
	return card, reduced, err
}

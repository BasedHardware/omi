// Package detailread is the conversation detail read around row preparation (SCA-9191):
// which stored row a detail request serves, the provenance check, and the live-recap and
// generated-note presentation Python applies before it returns the row.
//
// Oracle, BasedHardware/omi origin/main: routers/conversations.py _get_valid_conversation_by_id
// (follow_sync_bridge=True), the source check and the live-summary block of
// get_conversation_by_id; database/sync_conversation_snapshot.py resolve_snapshot and
// read_redirected; database/conversations_v3_processing.py read_live_summary;
// config/conversations_v3.py live_recap_enabled; utils/conversations/render.py
// redact_legacy_live_recap_sections and present_generated_note_sections;
// utils/llm/meeting_notes_validation.py repair_note_citations (uuid_parentheticals_only).
//
// Nothing here writes. Where Python writes, Go answers instead (see Resolve and
// OwesEnrichment): a locked row is never healed, and a deferred row is never enriched.
package detailread

import (
	"maps"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// RefusalError is an answer Python gives as HTTPException(status_code=Status, detail=Detail).
// The response body is {"detail": Detail}.
type RefusalError struct {
	Status int
	Detail string
}

func (r RefusalError) Error() string { return r.Detail }

const (
	detailNotFound    = "Conversation not found"
	detailPaid        = "A paid plan is required to access this conversation."
	detailLockRetry   = "Saved conversation access could not be restored. Please retry."
	detailSourceOnly  = "Only source=omi is supported for provenance-constrained detail reads"
	maxRedirectHops   = 16
	maxRedirectIDSize = 256
)

func notFound() error { return RefusalError{http.StatusNotFound, detailNotFound} }

// Resolve is _get_valid_conversation_by_id(follow_sync_bridge=True) without the heal: the stored
// row a detail request serves, with Python's photos attached, or Python's refusal.
//
// A locked row is never healed. Python heals it when the owner is an active paid subscriber
// within allowance; Go answers 503 with Python's own retry text for every active paid owner
// (contract §4), and 402 otherwise, as Python does; now is the subscription's clock.
//
// Python prepares a row before it looks at it, and a row whose preparation reads as None is
// missing. blobAbsent reports that for a stored row (storedcodec's row_absent); Resolve asks it
// of the requested row before the bridge, recording and lock checks, and of a bridge's survivor
// after its hops, as Python prepares the survivor it hydrates. allowed is the rest of
// media_disclosure.is_visible over the served row (disclosure.Cards.Allowed), asked where Python
// asks it: after the marker, before the recording and lock checks.
func Resolve(src readmodel.Source, owner string, q readmodel.DetailQuery, now time.Time,
	blobAbsent func(readmodel.Stored) bool, allowed func(map[string]any) (bool, error),
) (readmodel.Stored, error) {
	row, found, err := src.Get(q.ID)
	if err != nil {
		return readmodel.Stored{}, err
	}
	if !found || len(row.Fields) == 0 || readmodel.Quarantined(row.Fields) || blobAbsent(row) {
		return readmodel.Stored{}, notFound()
	}
	bridged := truthy(row.Fields["deleted"])
	if bridged {
		if !truthy(row.Fields["sync_merged_into"]) {
			return readmodel.Stored{}, notFound()
		}
		if row, found, err = follow(src, owner, q.ID, row); err != nil || !found || blobAbsent(row) {
			return readmodel.Stored{}, orNotFound(err)
		}
	} else if found, err = unmarked(src, row); err != nil || !found {
		return readmodel.Stored{}, orNotFound(err)
	}
	// Python answers 404 for a raw recording whether or not it may be shown, so that is not asked.
	if truthy(row.Fields["recording"]) {
		return readmodel.Stored{}, notFound()
	}
	if shown, err := allowed(row.Fields); err != nil || !shown {
		return readmodel.Stored{}, orNotFound(err)
	}
	if truthy(row.Fields["is_locked"]) {
		return readmodel.Stored{}, lockAnswer(src, row.Fields, now)
	}
	return withPhotos(src, row, bridged)
}

// unmarked is media_disclosure.is_visible's marker check: a deletion marker hides a row that
// outlived it. Python looks up the stored id; Go looks up the document's too. The hops of a
// bridge are checked in follow.
func unmarked(src readmodel.Source, row readmodel.Stored) (bool, error) {
	for _, id := range row.MarkerIDs() {
		if gone, err := src.Tombstoned(id); err != nil || gone {
			return false, err
		}
	}
	return true, nil
}

func orNotFound(err error) error {
	if err != nil {
		return err
	}
	return notFound()
}

// lockAnswer is what Python answers for a locked row when it cannot heal it. PaidLockRecovery
// skips a processing_deferred row without reading the subscription; any failure to read the
// entitlement is RecoveryUnavailable (503).
func lockAnswer(src readmodel.Source, fields map[string]any, now time.Time) error {
	if !truthy(fields["processing_deferred"]) {
		active, paid, err := src.Subscription(now)
		if err != nil || active && paid {
			return RefusalError{http.StatusServiceUnavailable, detailLockRetry}
		}
	}
	return RefusalError{http.StatusPaymentRequired, detailPaid}
}

// follow is resolve_snapshot: every hop must be the owner's, carry its own id, and have no
// tombstone; the first row that is not deleted is the survivor, and only its quarantine counts.
// The first hop reuses the read the caller already made, where Python reads it again.
func follow(src readmodel.Source, owner, id string, first readmodel.Stored) (readmodel.Stored, bool, error) {
	seen := map[string]bool{}
	row := first
	for hop := range maxRedirectHops {
		if seen[id] || !redirectID(id) {
			return readmodel.Stored{}, false, nil
		}
		seen[id] = true
		found, err := hopRow(src, id, hop, &row)
		if err != nil || !found || !ownHop(row.Fields, owner, id) {
			return readmodel.Stored{}, false, err
		}
		if !truthy(row.Fields["deleted"]) {
			row.ID = id
			return row, !readmodel.Quarantined(row.Fields), nil
		}
		if id = asString(row.Fields["sync_merged_into"]); id == "" {
			return readmodel.Stored{}, false, nil
		}
	}
	return readmodel.Stored{}, false, nil
}

// redirectID is the id guard resolve_snapshot applies before each hop's reads.
func redirectID(id string) bool {
	return id != "" && !strings.Contains(id, "/") && len(id) <= maxRedirectIDSize
}

// hopRow reads the hop, then checks its tombstone, which Get reads with the row; hop 0 is the
// row already read.
func hopRow(src readmodel.Source, id string, hop int, row *readmodel.Stored) (bool, error) {
	if hop > 0 {
		next, found, err := src.Get(id)
		if err != nil || !found {
			return false, err
		}
		*row = next
	}
	gone, err := src.Tombstoned(id)
	return !gone && err == nil, err
}

// ownHop is `row and row.get('owner_uid', uid) == uid and row.get('id', current_id) == current_id`.
func ownHop(fields map[string]any, owner, id string) bool {
	if len(fields) == 0 {
		return false
	}
	if v, ok := fields["owner_uid"]; ok && v != any(owner) {
		return false
	}
	if v, ok := fields["id"]; ok && v != any(id) {
		return false
	}
	return true
}

// withPhotos is the with_photos decorator on the served row: a row without an id key gets no
// photos; non-empty stored photos stay; has_photos False means none, without a read. A followed
// bridge then gains its path id, after photos, as read_redirected's setdefault does.
func withPhotos(src readmodel.Source, row readmodel.Stored, bridged bool) (readmodel.Stored, error) {
	fields := make(map[string]any, len(row.Fields)+1)
	maps.Copy(fields, row.Fields)
	if id, ok := fields["id"]; ok && !truthy(fields["photos"]) {
		if hasPhotos, isBool := fields["has_photos"].(bool); isBool && !hasPhotos {
			fields["photos"] = []any{}
		} else {
			photos, err := src.Photos(asString(id))
			if err != nil {
				return readmodel.Stored{}, err
			}
			if photos == nil {
				photos = []any{}
			}
			fields["photos"] = photos
		}
	}
	if _, ok := fields["id"]; bridged && !ok {
		fields["id"] = row.ID
	}
	row.Fields = fields
	return row, nil
}

// CheckSource is the router's provenance check, after Resolve and preparation: only source=omi
// is supported (400), and a row from elsewhere reads as missing (404).
func CheckSource(r readmodel.Row, q readmodel.DetailQuery) error {
	if q.Source == nil {
		return nil
	}
	if *q.Source != "omi" {
		return RefusalError{http.StatusBadRequest, detailSourceOnly}
	}
	if s, ok := r["source"].(string); !ok || s != "omi" {
		return notFound()
	}
	return nil
}

// OwesEnrichment reports the branch where Python enriches a deferred row on first open
// (routers/conversations.py get_conversation_by_id, may_enrich): it reacquires the row's
// processing lease, starts the LLM pass and answers the row as processing. Go never takes it:
// when this is true the caller must not serve the row. It is called after detail visibility,
// as Python checks it. X-Omi-Recording-Detail requests stay on Python, so explicit_open is false.
func OwesEnrichment(r readmodel.Row, q readmodel.DetailQuery) bool {
	mayEnrich := !q.StatusPoll && !truthy(r["idle_backlog"])
	return mayEnrich && truthy(r["deferred"]) && !truthy(r["processing_deferred"])
}

// OpensUnopened reports the branch where Python promotes a deferred first summary on a GUI open
// (routers/conversations.py get_conversation_by_id, v3_unopened.promote): it writes the row and
// answers it with tile_state writing. Go never takes it: when this is true the caller must not
// serve the row. It is called after detail visibility, as Python checks it.
func OpensUnopened(r readmodel.Row, q readmodel.DetailQuery) bool {
	return !q.StatusPoll && q.Opens && truthy(r["v3_unopened"])
}

// LiveSummary is the live-summary block of get_conversation_by_id, routers/conversations.py
// lines 1916-1924 on origin/main 1dface029431: the live recap preview when liveRecap, else the
// legacy recap redaction; then the stored live_summary and v3_live_summary are dropped and the
// preview, if any, is served as live_summary. liveRecap must be
// `r["id"] == q.ID && LiveRecap(owner, cohort)`: a followed bridge never reads the live recap.
//
// Order: after Resolve, preparation, CheckSource and detail visibility, and before
// homeproject.DetailHold (Python's transcribing_hold.project and historical_projection.project,
// lines 1925-1927), which reads the redacted sections; PresentNoteSections runs last.
func LiveSummary(r readmodel.Row, c crypt.Codec, owner string, liveRecap bool) readmodel.Row {
	out := make(readmodel.Row, len(r)+1)
	maps.Copy(out, r)
	var preview map[string]any
	if liveRecap {
		preview = readLiveSummary(c, owner, out)
	} else {
		redactLegacyLiveRecap(out)
	}
	delete(out, "live_summary")
	delete(out, "v3_live_summary")
	delete(out, "v3_early_name")
	if preview != nil {
		out["live_summary"] = preview
	}
	return out
}

// LiveRecap is live_recap_enabled: cohort is CONVERSATIONS_V3_LIVE_RECAP_COHORT, a list of
// uid:<uid> tokens only. Anything else, or a member with a glob character, closes the cohort.
func LiveRecap(owner, cohort string) bool {
	if !validUID(owner) {
		return false
	}
	members := map[string]bool{}
	for token := range strings.SplitSeq(cohort, ",") {
		if !strings.HasPrefix(strings.ToLower(pyStrip(token)), "uid:") {
			return false
		}
		kind, value, sep := strings.Cut(pyStrip(token), ":")
		value = pyStrip(value)
		if !sep || value == "" || strings.ToLower(pyStrip(kind)) != "uid" || !validUID(value) {
			return false
		}
		members[value] = true
	}
	for member := range members {
		if strings.ContainsAny(member, "*?[]") {
			return false
		}
	}
	return members[owner]
}

// validUID is config/rollout_cohorts.py valid_uid.
func validUID(uid string) bool {
	return uid != "" && pyStrip(uid) == uid && !strings.Contains(uid, "/") &&
		!strings.HasPrefix(uid, "_ramp") && len(uid) <= maxRedirectIDSize
}

// truthy is Python's bool() over the values docstore decodes.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case int64:
		return x != 0
	case int:
		return x != 0
	case float64:
		return x != 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	case []byte:
		return len(x) > 0
	case time.Time:
		return true
	default:
		return true
	}
}

func asString(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func asList(v any) []any {
	list, ok := v.([]any)
	if !ok {
		return nil
	}
	return list
}

func asMap(v any) map[string]any {
	m, ok := v.(map[string]any)
	if !ok {
		return nil
	}
	return m
}

func asTime(v any) time.Time {
	t, ok := v.(time.Time)
	if !ok {
		return time.Time{}
	}
	return t
}

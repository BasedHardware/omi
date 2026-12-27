package speakerstailstore

import (
	"context"
	"encoding/json"
	"errors"
	"path"
	"slices"
	"strconv"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type voiceKey struct {
	scope, label string
	number       int
}

func canonical(s string) string {
	if v, ok := strings.CutPrefix(s, "SPEAKER_"); ok {
		if n, err := strconv.ParseUint(v, 10, 64); err == nil {
			return "SPEAKER_" + strconv.FormatUint(n, 10)
		}
	}
	return s
}

func voiceOf(m row) voiceKey {
	scope := str(m["speaker_id_scope"])
	if scope == "" {
		return voiceKey{number: int(integer(m["speaker_id"]))}
	}
	return voiceKey{scope: scope, label: canonical(str(m["speaker"]))}
}

func recordDefault(receipt, identity row, k voiceKey) {
	if k.scope == "" {
		bySpeaker := object(receipt["speakers"])
		bySpeaker[strconv.Itoa(k.number)] = identity
		receipt["speakers"] = bySpeaker
		return
	}
	key, err := json.Marshal([2]string{k.scope, k.label})
	if err != nil {
		return
	}
	voices := object(receipt["voices"])
	voices[string(key)] = identity
	receipt["voices"] = voices
}

func started(m row) time.Time {
	t := stamp(m["started_at"])
	if t.IsZero() {
		return stamp(m["created_at"])
	}
	return t
}

func segments(m row) []api.Segment {
	raw := array(m["transcript_segments"])
	out := make([]api.Segment, 0, len(raw))
	for _, v := range raw {
		l := object(v)
		speakerID, _ := transcriptparts.Number(l["speaker_id"])
		start, _ := transcriptparts.Number(l["start"])
		end, _ := transcriptparts.Number(l["end"])
		seg := api.Segment{ID: str(l["id"]), Speaker: str(l["speaker"]), SpeakerID: int(speakerID), Text: str(l["text"]), Start: start, End: end, IsUser: l["is_user"] == true}
		seg.StreamSpeaker = canonical(seg.Speaker)
		if id := str(l["person_id"]); id != "" {
			seg.PersonID = &id
		}
		if scope := str(l["speaker_id_scope"]); scope != "" {
			seg.SpeakerIDScope = &scope
		}
		out = append(out, seg)
	}
	return out
}

type recording struct {
	rows     []row
	coverage string
}

func (s *Store) members(ctx context.Context, c apix.Call, id string) (recording, error) {
	uid := c.Tenant()
	var rec recording
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		_, anchor, e := conversation(tx, uid, id)
		if e != nil {
			return e
		}
		lines, e := s.recordingLines(tx, uid, anchor)
		if e != nil {
			return e
		}
		if len(lines) > 10000 {
			return api.ErrLimit
		}
		rec = recording{[]row{anchor}, "partial"}
		if anchor["v3_derived"] == true {
			rec.coverage = "complete"
			return nil
		}
		root, e := docstore.Doc("users", uid)
		if e != nil {
			return e
		}
		return s.expand(&rec, tx, uid, root, anchor)
	})
	if errors.Is(err, docstore.ErrDeletionsUnread) {
		return recording{}, &apix.Error{Status: 503, Reason: "speaker_refused", Detail: "Transcript unavailable", Header: map[string]string{"Retry-After": "2"}}
	}
	return rec, fence(err)
}

func (s *Store) recordingLines(tx *docstore.Tx, uid string, m row) ([]any, error) {
	lines, err := transcriptparts.ReadSegments(tx, s.Codec, uid, str(m["id"]), m)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: "speaker_refused", Detail: "Transcript unavailable"}
	}
	m["transcript_segments"] = lines
	return lines, nil
}

func (s *Store) expand(rec *recording, tx *docstore.Tx, uid string, root docstore.Ref, anchor row) error {
	scopes := scopesOf(anchor)
	if len(scopes) == 0 || len(scopes) > 30 {
		return nil
	}
	rows, complete, err := lineage(tx, root, anchor, scopes)
	if err != nil {
		return err
	}
	if len(rows) > 64 {
		return nil
	}
	gone, err := removed(tx, uid, root, rows)
	if err != nil {
		return errors.Join(docstore.ErrDeletionsUnread, err)
	}
	count := len(array(anchor["transcript_segments"]))
	indexed := false
	for _, doc := range rows {
		m := doc.Fields
		m["id"] = path.Base(doc.Path)
		if m["recording_speaker_scopes_at_creation"] != true {
			complete = false
		}
		if m["id"] == anchor["id"] {
			indexed = true
			continue
		}
		if gone[str(m["id"])] || m["deleted"] == true || m["is_locked"] == true || m["discarded"] == true || m["v3_derived"] == true || playback.Quarantined(m) {
			complete = false
			continue
		}
		lines, err := s.recordingLines(tx, uid, m)
		if err != nil {
			return err
		}
		count += len(lines)
		if count > 10000 || len(rec.rows) == 64 {
			rec.rows = rec.rows[:1]
			return nil
		}
		rec.rows = append(rec.rows, m)
	}
	if indexed && complete {
		rec.coverage = "complete"
	}
	return nil
}

// removed names the conversations among rows that no longer exist for their
// owner. A marker counts under the document id and under the stored id.
func removed(tx *docstore.Tx, uid string, root docstore.Ref, rows []docstore.ScanRow) (map[string]bool, error) {
	if len(rows) == 0 {
		return map[string]bool{}, nil
	}
	ids := make(map[docstore.Ref][]string, len(rows))
	refs := make([]docstore.Ref, 0, len(rows))
	for _, doc := range rows {
		id := path.Base(doc.Path)
		for _, key := range markerIDs(id, doc.Fields) {
			ref, err := docstore.Doc("users", uid, "deleted_conversations", key)
			if err != nil {
				return nil, err
			}
			if ids[ref] == nil {
				refs = append(refs, ref)
			}
			ids[ref] = append(ids[ref], id)
		}
	}
	found, err := tx.ExistingChildren(root, "deleted_conversations", refs)
	if err != nil {
		return nil, err
	}
	gone := make(map[string]bool, len(found))
	for ref := range found {
		for _, id := range ids[ref] {
			gone[id] = true
		}
	}
	return gone, nil
}

// markerIDs lists the ids a deletion marker of this conversation can have.
func markerIDs(id string, m row) []string {
	if stored := str(m["id"]); stored != "" && stored != id {
		return []string{id, stored}
	}
	return []string{id}
}

// Transcript projects recording members in chronological order.
func (s *Store) Transcript(ctx context.Context, c apix.Call, id string) (api.Transcript, error) {
	rec, err := s.members(ctx, c, id)
	if err != nil {
		return api.Transcript{}, err
	}
	slices.SortFunc(rec.rows, func(a, b row) int {
		if n := started(a).Compare(started(b)); n != 0 {
			return n
		}
		return strings.Compare(str(a["id"]), str(b["id"]))
	})
	v := api.Transcript{Coverage: rec.coverage}
	var origin time.Time
	for _, m := range rec.rows {
		t := started(m)
		if origin.IsZero() {
			origin = t
		}
		v.Conversations = append(v.Conversations, api.Member{ID: str(m["id"]), RecordingOffsetSeconds: t.Sub(origin).Seconds(), TranscriptSegments: segments(m)})
	}
	return v, nil
}

type targets map[string]map[string]voiceKey

func (t targets) add(cid, id string, key voiceKey) {
	if t[cid] == nil {
		t[cid] = map[string]voiceKey{}
	}
	t[cid][id] = key
}

func selected(l row, s api.Selection, whole bool) bool {
	if s.SpeakerID != nil && l["speaker_id"] != int64(*s.SpeakerID) {
		return false
	}
	k := voiceOf(l)
	if s.Voice != nil {
		return k.scope == s.Voice.SpeakerIDScope && k.label == canonical(s.Voice.StreamSpeaker)
	}
	return !whole || s.SpeakerID == nil || k.scope == ""
}

func (rec *recording) plan(r api.Edit) (targets, error) {
	t := targets{}
	expand := map[voiceKey]bool{}
	if r.Voice != nil {
		expand[voiceKey{scope: r.Voice.SpeakerIDScope, label: canonical(r.Voice.StreamSpeaker)}] = true
	}
	byID := map[string]map[string]row{}
	for _, m := range rec.rows {
		lines := map[string]row{}
		for _, v := range array(m["transcript_segments"]) {
			l := object(v)
			lines[str(l["id"])] = l
		}
		byID[str(m["id"])] = lines
	}
	for _, sel := range r.Selections {
		for _, id := range sel.SegmentIDs {
			l := byID[sel.ConversationID][id]
			if l == nil || !selected(l, sel, r.WholeRecording) {
				return nil, api.ErrStale
			}
			k := voiceOf(l)
			t.add(sel.ConversationID, id, k)
			if r.WholeRecording && k.scope != "" {
				expand[k] = true
			}
		}
	}
	t.expand(byID, expand, r.WholeRecording)
	if len(t) == 0 {
		return nil, api.ErrStale
	}
	return t, t.checkScopes()
}

// Rename validates the full selection before committing individual members.
func (s *Store) Rename(ctx context.Context, c apix.Call, r api.Edit) (api.Changes, error) {
	rec, err := s.members(ctx, c, r.ID)
	if err != nil {
		return api.Changes{}, err
	}
	plan, err := rec.plan(r)
	if err != nil {
		return api.Changes{}, err
	}
	out := api.Changes{Coverage: rec.coverage}
	for _, m := range rec.rows {
		cid := str(m["id"])
		ids := plan[cid]
		if len(ids) == 0 {
			out.Coverage = "partial"
			continue
		}
		a := assignment{ConversationID: cid, targets: ids, person: r.PersonID, owner: r.IsUser, train: r.UseForSpeechTraining, defaults: r.WholeRecording || r.Voice != nil}
		v, e := s.commit(ctx, c, a)
		item := api.Count{ConversationID: cid, AppliedCount: v.count}
		if e != nil {
			msg := "save_failed"
			if errors.Is(e, api.ErrStale) || errors.Is(e, api.ErrMissing) || errors.Is(e, api.ErrLocked) {
				msg = "stale_speaker"
			}
			item.Error = &msg
			out.Coverage = "partial"
		}
		out.Conversations = append(out.Conversations, item)
		out.AppliedCount += v.count
	}
	return out, nil
}

func scopesOf(anchor row) []string {
	var scopes []string
	for _, line := range segments(anchor) {
		if line.SpeakerIDScope != nil && !slices.Contains(scopes, *line.SpeakerIDScope) {
			scopes = append(scopes, *line.SpeakerIDScope)
		}
	}
	return scopes
}

func (t targets) expand(byID map[string]map[string]row, expand map[voiceKey]bool, whole bool) {
	for cid, lines := range byID {
		local := map[voiceKey]bool{}
		for _, k := range t[cid] {
			local[k] = whole && k.scope == ""
		}
		for id, l := range lines {
			k := voiceOf(l)
			if expand[k] || local[k] {
				t.add(cid, id, k)
			}
		}
	}
}

// Legacy rows can share an origin even when the scope index was added late.
// Treat every unindexed sibling as proof of partial coverage.
func lineage(tx *docstore.Tx, root docstore.Ref, anchor row, scopes []string) ([]docstore.ScanRow, bool, error) {
	filters := []docstore.Filter{{Field: "recording_speaker_scopes", Operator: "array-contains-any", Value: scopes}}
	external := object(anchor["external_data"])
	origin := str(external["recording_origin_id"])
	if origin == "" {
		origin = str(external["recording_session_id"])
	}
	if origin != "" {
		for _, field := range []string{"recording_origin_id", "recording_session_id"} {
			filters = append(filters, docstore.Filter{Field: "external_data." + field, Operator: "==", Value: origin})
		}
	}
	var rows []docstore.ScanRow
	seen := map[string]bool{}
	indexed := true
	for i, f := range filters {
		hits, err := tx.ScanChildren(root, docstore.GroupScan{Collection: "conversations", FullDocument: true, Limit: 65, Filters: []docstore.Filter{f}})
		if err != nil {
			return nil, false, err
		}
		for _, doc := range hits {
			if seen[doc.Path] {
				continue
			}
			indexed = indexed && i == 0
			seen[doc.Path] = true
			rows = append(rows, doc)
			if len(rows) > 64 {
				return rows, false, nil
			}
		}
	}
	return rows, indexed, nil
}

func (t targets) checkScopes() error {
	scopes := map[string]bool{}
	for _, ids := range t {
		for _, k := range ids {
			if k.scope != "" {
				scopes[k.scope] = true
			}
		}
	}
	if len(scopes) > 30 {
		return api.ErrLimit
	}
	return nil
}

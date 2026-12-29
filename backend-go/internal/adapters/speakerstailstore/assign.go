package speakerstailstore

import (
	"context"
	"crypto/rand"

	"maps"
	"slices"
	"strconv"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type assignment struct {
	api.Speaker
	ids          []string
	kind         string
	rejected     *string
	person       *string
	owner, train bool
	card         *api.Answer
	targets      map[string]voiceKey
	defaults     bool
}
type result struct {
	product  api.Conversation
	effects  Retraction
	person   *string
	enrolled bool
	count    int
}

// Reject commits a negative assignment before retiring audio.
func (s *Store) Reject(ctx context.Context, c apix.Call, r api.Rejection) (api.Conversation, error) {
	v, err := s.commit(ctx, c, assignment{Speaker: r.Speaker, ids: r.SegmentIDs, kind: r.Kind, rejected: r.PersonID})
	return v.product, err
}

// Answer applies an owner excerpt or a whole-speaker card answer.
func (s *Store) Answer(ctx context.Context, c apix.Call, r api.Answer) (api.AnswerResult, error) {
	uid := c.Tenant()
	if r.Kind == "owner_check" {
		err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error { _, _, e := conversation(tx, uid, r.ConversationID); return e })
		if err != nil {
			return api.AnswerResult{}, fence(err)
		}
		out, e := s.Evidence.OwnerAnswer(ctx, c, r)
		return out, s.invalidate(ctx, c, e)
	}
	a := assignment{ConversationID: r.ConversationID, SpeakerID: *r.SpeakerID, card: &r}
	switch r.Answer {
	case "me":
		a.owner = true
	case "person":
		a.person = r.PersonID
		a.train = true
	case "new_person":
		a.train = true
	case "not_a_person":
		a.kind = r.Answer
	case "someone_else":
		if r.Kind == "confirm_person" {
			a.kind = "not_person"
			a.rejected = r.SuggestedPersonID
		}
	}
	v, err := s.commit(ctx, c, a)
	return api.AnswerResult{Status: "ok", PersonID: v.person, QualityOutcome: quality(r, v), VoiceSampleQueued: v.effects.Queued}, err
}

func quality(r api.Answer, v result) string {
	switch {
	case r.Answer == "skip":
		return "skipped"
	case r.Origin == "auto_user":
		if r.Answer == "me" {
			return "owner_auto_confirmed"
		}
		return "owner_auto_rejected"
	case r.Origin == "auto_person":
		if r.Answer == "person" && v.person != nil && r.SuggestedPersonID != nil && *v.person == *r.SuggestedPersonID {
			return "person_auto_confirmed"
		}
		return "person_auto_corrected"
	case r.Answer == "me":
		return "owner_missed"
	case v.person != nil:
		if v.enrolled {
			return "person_missed_known"
		}
		return "person_not_enrolled"
	}
	return "unknown_voice"
}

func (s *Store) commit(ctx context.Context, c apix.Call, a assignment) (result, error) {
	uid := c.Tenant()
	now := s.Clock.Now().UTC()
	var out result
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var err error
		out, err = s.apply(tx, uid, a, now)
		return err
	})
	if err != nil {
		return result{}, fence(err)
	}
	for _, path := range out.effects.Removed {
		if c.Err() == nil {
			if e := s.Audio.DeleteProfile(ctx, c, path); e != nil {
				continue
			}
		}
	}
	return out, s.invalidate(ctx, c, nil)
}

func (s *Store) apply(tx *docstore.Tx, uid string, a assignment, now time.Time) (result, error) {
	var out result
	ref, m, err := conversation(tx, uid, a.ConversationID)
	if err != nil {
		return out, err
	}
	stateRef, st, err := state(tx, uid)
	if err != nil {
		return out, err
	}
	if a.card != nil && a.card.Answer == "skip" {
		return out, saveState(tx, stateRef, st, a, 0, now)
	}
	_, inline := m["transcript_segments"].([]any)
	if !inline || m["transcript_segments_compressed"] == true || m["manual_speaker_assignments_compressed"] == true || m["data_protection_level"] == "enhanced" {
		return out, api.ErrStale
	}
	ids, err := a.resolve(m)
	if err != nil {
		return out, err
	}
	out.count = len(ids)
	_, user, err := get(tx, uid)
	if err != nil {
		return out, err
	}
	a.train = a.train && user[profiles] != false
	create, err := a.resolvePerson(tx, uid, now, &out)
	if err != nil {
		return out, err
	}
	receipt := object(m["manual_speaker_assignments"])
	generation := integer(receipt["generation"]) + 1
	receipt["generation"] = generation
	a.label(m, receipt, ids, generation, now)
	if s.Effects == nil {
		return out, api.ErrBusy
	}
	out.effects, err = s.Effects.Assignment(tx, uid, Decision{ConversationID: a.ConversationID, SegmentIDs: ids, PersonID: a.person, IsUser: a.owner, Train: a.train, Generation: generation})
	if err != nil {
		return out, err
	}
	if err = create(); err != nil {
		return out, err
	}
	if err = tx.Update(ref, row{"transcript_segments": m["transcript_segments"], "manual_speaker_assignments": receipt}); err != nil {
		return out, err
	}
	if a.targets == nil {
		if err = saveState(tx, stateRef, st, a, generation, now); err != nil {
			return out, err
		}
	}
	out.product = product(m)
	return out, nil
}

func product(m row) api.Conversation {
	out := api.Conversation{}
	for _, k := range []string{"id", "created_at", "started_at", "finished_at", "structured", "language", "source", "status", "discarded", "deleted", "is_locked", "category", "folder_id", "starred", "visibility"} {
		if v, ok := m[k]; ok {
			out[k] = v
		}
	}
	out["transcript_segments"] = publicLines(m)
	return out
}

func publicLines(m row) []row {
	lines := []row{}
	for _, raw := range array(m["transcript_segments"]) {
		l := object(raw)
		v := row{}
		for _, k := range []string{"id", "start", "end", "text", "original_text", "speaker", "speaker_id", "speaker_id_scope", "person_id", "is_user", "speaker_label_source", "speaker_identity_status", "translations", "speech_profile_processed", "stt_provider"} {
			if x, ok := l[k]; ok {
				v[k] = x
			}
		}
		lines = append(lines, v)
	}
	return lines
}

func (a *assignment) resolvePerson(tx *docstore.Tx, uid string, now time.Time, out *result) (func() error, error) {
	if a.card != nil && a.card.Answer == "new_person" {
		name := strings.TrimSpace(*a.card.Name)
		root, err := docstore.Doc("users", uid)
		if err != nil {
			return nil, err
		}
		rows, err := tx.ScanChildren(root, docstore.GroupScan{Collection: "people", Filters: []docstore.Filter{{Field: "name", Operator: "==", Value: name}}, Fields: []string{"id"}, Limit: 1})
		if err != nil {
			return nil, err
		}
		if len(rows) == 0 {
			return a.createPerson(tx, uid, name, now, out)
		}
		id := str(rows[0].Fields["id"])
		a.person = &id
	}
	out.person = a.person
	if a.person != nil {
		_, m, err := get(tx, uid, "people", *a.person)
		if err != nil {
			return nil, err
		}
		if len(m) == 0 || m["deleted"] == true {
			return nil, api.ErrMissing
		}
		out.enrolled = m["speaker_embedding"] != nil
	}
	return func() error { return nil }, nil
}

func (a *assignment) resolve(m row) ([]string, error) {
	ids := []string{}
	seen := map[string]bool{}
	for _, raw := range array(m["transcript_segments"]) {
		line := object(raw)
		id := str(line["id"])
		if !a.includes(id, line) {
			continue
		}
		if id == "" || seen[id] {
			return nil, api.ErrStale
		}
		seen[id] = true
		ids = append(ids, id)
	}
	if len(ids) < len(a.targets) {
		return nil, api.ErrStale
	}
	for _, id := range a.ids {
		if !seen[id] {
			return nil, api.ErrStale
		}
	}
	if len(ids) == 0 {
		return nil, api.ErrMissing
	}
	return ids, nil
}

func (a *assignment) label(m, receipt row, ids []string, generation int64, now time.Time) {
	identity := row{"generation": generation, "is_user": a.owner, "person_id": a.person, "decided_at": now.Format(time.RFC3339Nano)}
	if !a.train {
		identity["use_for_speech_training"] = false
	}
	if a.kind != "" {
		identity["rejection"] = row{"kind": a.kind, "person_id": a.rejected}
	}
	entries := object(receipt["segments"])
	whole := len(a.ids) == 0 && a.targets == nil
	selected := map[string]bool{}
	for _, id := range ids {
		selected[id] = true
	}
	for _, raw := range array(m["transcript_segments"]) {
		line := object(raw)
		id := str(line["id"])
		if !selected[id] {
			continue
		}
		updateProvenance(line, a)
		line["speaker_match_source"] = nil
		line["is_user"] = a.owner
		line["person_id"] = a.person
		if whole {
			delete(entries, id)
			continue
		}
		entry := maps.Clone(identity)
		entry["speaker_id"] = line["speaker_id"]
		if scope := line["speaker_id_scope"]; scope != nil {
			entry["speaker_id_scope"] = scope
		}
		entries[id] = entry
		if a.defaults {
			recordDefault(receipt, identity, voiceOf(line))
		}
	}
	if whole {
		speakers := object(receipt["speakers"])
		speakers[strconv.Itoa(a.SpeakerID)] = identity
		receipt["speakers"] = speakers
	}
	if len(entries) > 0 {
		receipt["segments"] = entries
	} else {
		delete(receipt, "segments")
	}
}

func saveState(tx *docstore.Tx, ref docstore.Ref, m row, a assignment, generation int64, now time.Time) error {
	if a.card != nil {
		answers := recentAnswers(m, now)
		answers[a.card.PromptID] = now
		m["answered"] = answers
		m["last_answered_at"] = now
		m["consecutive_dismissals"] = 0
	}
	if generation > 0 {
		ignored := object(m["ignored_voices"])
		key, marker := findMarker(ignored, a.Speaker)
		if marker != nil {
			delete(ignored, key)
		}
		if a.kind == "not_a_person" {
			ignored[markerKey(a.Speaker)] = row{"conversation_id": a.ConversationID, "speaker_id": a.SpeakerID, "assignment_generation": generation, "ignored_at": now}
		}
		if marker != nil || a.kind == "not_a_person" {
			m["ignored_voices"] = ignored
		}
	}
	if len(m) == 0 {
		return nil
	}
	return tx.Set(ref, m)
}

func (a *assignment) createPerson(tx *docstore.Tx, uid, name string, now time.Time, out *result) (func() error, error) {
	id := rand.Text()
	a.person = &id
	out.person = &id
	ref, e := docstore.Doc("users", uid, "people", id)
	if e != nil {
		return nil, e
	}
	gen, m, e := get(tx, uid, "people_meta", "generation")
	if e != nil {
		return nil, e
	}
	return func() error {
		if e := tx.Create(ref, row{"id": id, "name": name, "created_at": now, "updated_at": now}); e != nil {
			return e
		}
		return tx.Merge(gen, row{"generation": integer(m["generation"]) + 1})
	}, nil
}

func (a *assignment) includes(id string, line row) bool {
	if a.targets != nil {
		expected, ok := a.targets[id]
		return ok && voiceOf(line) == expected
	}
	return (len(a.ids) == 0 || slices.Contains(a.ids, id)) && line["speaker_id"] == int64(a.SpeakerID)
}

func updateProvenance(line row, a *assignment) {
	line["speaker_label_source"] = nil
	line["speaker_identity_status"] = "unknown"
	if a.owner || a.person != nil {
		line["speaker_label_source"] = "manual"
		line["speaker_identity_status"] = "not_user"
		if a.owner {
			line["speaker_identity_status"] = "user"
		}
	}
}

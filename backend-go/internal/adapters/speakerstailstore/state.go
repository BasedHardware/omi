package speakerstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"path"
	"strconv"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const (
	privacyVersion = "speaker_auto_enroll_privacy_version"
	profiles       = "save_other_voice_profiles"
	prompts        = "speaker_tag_prompts_enabled"
)

func state(tx *docstore.Tx, uid string) (docstore.Ref, row, error) {
	return get(tx, uid, "speaker_tag_prompts", "state")
}

// Settings merges preference changes and retracts disallowed evidence.
func (s *Store) Settings(ctx context.Context, c apix.Call, p api.Patch) (api.Settings, error) {
	uid := c.Tenant()
	var out api.Settings
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		ref, user, e := get(tx, uid)
		if e != nil {
			return e
		}
		out = api.Settings{SpeakerTagPromptsEnabled: user[prompts] != false, SaveOtherVoiceProfiles: user[profiles] != false}
		changes := row{}
		if p.SaveOtherVoiceProfiles != nil {
			out.SaveOtherVoiceProfiles = *p.SaveOtherVoiceProfiles
			changes[profiles] = *p.SaveOtherVoiceProfiles
		}
		if p.SpeakerTagPromptsEnabled != nil {
			out.SpeakerTagPromptsEnabled = *p.SpeakerTagPromptsEnabled
			changes[prompts] = *p.SpeakerTagPromptsEnabled
		}
		if len(changes) == 0 {
			return nil
		}
		if _, ok := user[privacyVersion].(int64); !ok && user[privacyVersion] != nil {
			return api.ErrStale
		}
		changes[privacyVersion] = integer(user[privacyVersion]) + 1
		if !out.SaveOtherVoiceProfiles || user["private_cloud_sync_enabled"] == false {
			if e = s.retract(tx, uid, user); e != nil {
				return e
			}
			changes["speaker_auto_enroll_people"] = []string{}
			changes["speaker_auto_enroll_authority"] = row{}
		}
		if len(user) == 0 {
			return tx.Merge(ref, changes)
		}
		return tx.Update(ref, changes)
	})
	return out, s.invalidate(ctx, c, err)
}

func (s *Store) retract(tx *docstore.Tx, uid string, user row) error {
	var people []docstore.Ref
	for _, pid := range array(user["speaker_auto_enroll_people"]) {
		ref, person, e := get(tx, uid, "people", str(pid))
		if e != nil {
			return e
		}
		if len(person) > 0 {
			people = append(people, ref)
		}
	}
	gen, m, err := get(tx, uid, "people_meta", "generation")
	if err != nil {
		return err
	}
	if user["speaker_recurring_voices"] != nil {
		if s.Effects == nil {
			return api.ErrBusy
		}
		if err = s.Effects.RetractRecurring(tx, uid, user); err != nil {
			return err
		}
	}
	for _, ref := range people {
		if err = tx.Update(ref, row{"speaker_auto_enroll_pool": docstore.DeleteField, "updated_at": s.Clock.Now()}); err != nil {
			return err
		}
	}
	if len(people) == 0 {
		return nil
	}
	return tx.Merge(gen, row{"generation": integer(m["generation"]) + int64(len(people))})
}

// Restore removes only exclusions covered by the marker generation.
func (s *Store) Restore(ctx context.Context, c apix.Call, r api.Speaker) error {
	uid := c.Tenant()
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		ref, m, e := state(tx, uid)
		if e != nil {
			return e
		}
		ignored := object(m["ignored_voices"])
		key, marker := findMarker(ignored, r)
		if marker == nil {
			return api.ErrMissing
		}
		delete(ignored, key)
		answers := object(m["answered"])
		for _, kind := range []string{"owner_check", "identify", "confirm_person"} {
			delete(answers, api.PromptID(r.ConversationID, r.SpeakerID, kind))
		}
		if generation, ok := marker["assignment_generation"].(int64); ok {
			if e = restoreReceipt(tx, uid, r, generation); e != nil {
				return e
			}
		}
		return tx.Update(ref, row{"ignored_voices": ignored, "answered": answers})
	})
	return s.invalidate(ctx, c, err)
}

func findMarker(ignored row, r api.Speaker) (string, row) {
	for k, v := range ignored {
		m := object(v)
		if m["conversation_id"] == r.ConversationID && m["speaker_id"] == int64(r.SpeakerID) {
			return k, m
		}
	}
	return "", nil
}

func restoreReceipt(tx *docstore.Tx, uid string, r api.Speaker, generation int64) error {
	ref, m, err := get(tx, uid, "conversations", r.ConversationID)
	if err != nil || m["deleted"] == true {
		return err
	}
	if m["manual_speaker_assignments_compressed"] == true {
		return api.ErrStale
	}
	receipt := object(m["manual_speaker_assignments"])
	changed := false
	for _, section := range []string{"speakers", "segments"} {
		entries := object(receipt[section])
		for key, v := range entries {
			entry := object(v)
			matches := section == "speakers" && key == strconv.Itoa(r.SpeakerID) || section == "segments" && entry["speaker_id"] == int64(r.SpeakerID)
			if matches && restorable(entry, generation) {
				delete(entries, key)
				changed = true
			}
		}
		if len(entries) == 0 {
			delete(receipt, section)
		}
	}
	if !changed {
		return nil
	}
	receipt["generation"] = integer(receipt["generation"]) + 1
	return tx.Update(ref, row{"manual_speaker_assignments": receipt})
}

func restorable(entry row, limit int64) bool {
	gen, ok := entry["generation"].(int64)
	kind := object(entry["rejection"])["kind"]
	return ok && gen <= limit && (kind == nil || kind == "not_a_person") && entry["is_user"] != true && str(entry["person_id"]) == ""
}

func pacing(user, m row, now time.Time) api.PromptSet {
	v := api.PromptSet{SaveOtherVoiceProfiles: user[profiles] != false, Status: "disabled"}
	if user[prompts] == false {
		return v
	}
	v.FirstTime = m["first_shown_at"] == nil
	wait := 20 * time.Hour
	if integer(m["consecutive_dismissals"]) >= 3 {
		wait = 7 * 24 * time.Hour
	}
	until := stamp(m["last_shown_at"]).Add(wait)
	empty := stamp(m["last_empty_check_at"]).Add(2 * time.Hour)
	switch {
	case until.After(now):
		v.Status = "cooldown"
		v.NextEligibleAt = &until
	case empty.After(now):
		v.Status = "no_candidates"
		v.NextEligibleAt = &empty
	default:
		v.Status = "ok"
	}
	return v
}

// Prompts applies pacing before querying recent conversations.
func (s *Store) Prompts(ctx context.Context, c apix.Call, excerpt bool) (api.PromptSet, error) {
	uid := c.Tenant()
	now := s.Clock.Now()
	var out api.PromptSet
	var candidates []api.Conversation
	var st State
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		root, user, e := get(tx, uid)
		if e != nil {
			return e
		}
		_, m, e := state(tx, uid)
		if e != nil {
			return e
		}
		out = pacing(user, m, now)
		if out.Status != "ok" {
			return nil
		}
		st = State{Answered: recentAnswers(m, now), Ignored: object(m["ignored_voices"]), SaveOthers: out.SaveOtherVoiceProfiles}
		since := now.Add(-48 * time.Hour)
		rows, e := tx.ScanChildren(root, docstore.GroupScan{Collection: "conversations", Limit: 30, FullDocument: true, Filters: []docstore.Filter{{Field: "created_at", Operator: ">=", Value: since}}, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}})
		if e != nil {
			return e
		}
		gone, e := removed(tx, uid, root, rows)
		if e != nil {
			return errors.Join(docstore.ErrDeletionsUnread, e)
		}
		candidates = recent(rows, gone, since)
		return nil
	})
	if err != nil || out.Status != "ok" {
		return out, fence(err)
	}
	if len(candidates) > 0 {
		out.Prompts, err = s.Evidence.Select(ctx, c, excerpt, candidates, st)
		if err != nil {
			return out, err
		}
	}
	if len(out.Prompts) == 0 {
		out.Status = "no_candidates"
		err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
			ref, m, e := state(tx, uid)
			if e != nil || stamp(m["last_answered_at"]).After(now) {
				return e
			}
			return tx.Merge(ref, row{"last_empty_check_at": now})
		})
	}
	return out, fence(err)
}

func recentAnswers(m row, now time.Time) row {
	a := object(m["answered"])
	for k, v := range a {
		if stamp(v).Before(now.Add(-7 * 24 * time.Hour)) {
			delete(a, k)
		}
	}
	return a
}

func markerKey(r api.Speaker) string {
	key := fmt.Sprintf("%s:%d", r.ConversationID, r.SpeakerID)
	escaped := strings.NewReplacer("\\", "\\\\", "`", "\\`").Replace(key)
	if len("ignored_voices.`"+escaped+"`.assignment_generation") > 1500 {
		return fmt.Sprintf("sha256:%x:", sha256.Sum256([]byte(key)))
	}
	return key
}

func recent(rows []docstore.ScanRow, gone map[string]bool, since time.Time) []api.Conversation {
	var candidates []api.Conversation

	for _, doc := range rows {
		v := doc.Fields
		v["id"] = path.Base(doc.Path)
		if !gone[str(v["id"])] && v["deleted"] != true && v["is_locked"] != true && v["discarded"] != true && !playback.Quarantined(v) && !started(v).Before(since) {
			candidates = append(candidates, v)
		}
	}
	return candidates
}

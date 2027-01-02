package speakerstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"path"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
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

// Restore removes only exclusions covered by the marker generation.
func (s *Store) Restore(ctx context.Context, c apix.Call, r api.Speaker) error {
	uid := c.Tenant()
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		ref, m, e := state(tx, uid)
		if e != nil {
			return e
		}
		ignored := object(m["ignored_voices"])
		if len(ignored) == 0 && pyvalue.Truthy(m["ignored_voices"]) {
			return api.ErrReceipt
		}
		key, marker := findMarker(ignored, r)
		if marker == nil {
			return api.ErrMissing
		}
		delete(ignored, key)
		answers := object(m["answered"])
		if len(answers) == 0 && pyvalue.Truthy(m["answered"]) {
			return api.ErrReceipt
		}
		for _, kind := range []string{"owner_check", "identify", "confirm_person"} {
			delete(answers, api.PromptID(r.ConversationID, r.SpeakerID, kind))
		}
		if e = s.restoreReceipt(tx, uid, r, marker["assignment_generation"]); e != nil {
			return e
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
		if !gone[str(v["id"])] && v["deleted"] != true && v["is_locked"] != true && v["discarded"] != true && !playback.Quarantined(v) && !playback.Withdrawn(v) && !started(v).Before(since) {
			candidates = append(candidates, v)
		}
	}
	return candidates
}

package speakerstailstore

import (
	"context"
	"maps"
	"path"
	"strings"
	"time"

	"github.com/google/uuid"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const (
	recurringIndex = "speaker_recurring_voices"
	revokedLinks   = "speaker_recurring_revoked_links"
	scrubJob       = "speaker_recurring_voice_scrub"
)

func resolved(user row) api.Settings {
	return api.Settings{SpeakerTagPromptsEnabled: user[prompts] == nil || pyvalue.Truthy(user[prompts]), SaveOtherVoiceProfiles: user[profiles] == nil || pyvalue.Truthy(user[profiles])}
}

// Settings commits the preference and indexed retractions together. An
// interrupted scrub leaves its checkpoint available for the next request.
func (s *Store) Settings(ctx context.Context, c apix.Call, p api.Patch) (api.Settings, error) {
	uid := c.Tenant()
	var user row
	if _, err := s.Docs.ReadTenantRoot(ctx, c, []string{prompts, profiles}, &user); err != nil {
		return api.Settings{}, err
	}
	out := resolved(user)
	if p.SaveOtherVoiceProfiles == nil && p.SpeakerTagPromptsEnabled == nil {
		return out, nil
	}
	if p.SaveOtherVoiceProfiles != nil {
		out.SaveOtherVoiceProfiles = *p.SaveOtherVoiceProfiles
	}
	if p.SpeakerTagPromptsEnabled != nil {
		out.SpeakerTagPromptsEnabled = *p.SpeakerTagPromptsEnabled
	}
	var pending row
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var e error
		pending, e = s.commitSettings(tx, uid, p)
		return e
	})
	if err == nil && len(pending) > 0 {
		if s.Scrub == nil {
			return out, api.ErrBusy
		}
		err = s.scrubRecurring(ctx, c, pending)
	}
	return out, s.invalidate(ctx, c, err)
}

func (s *Store) commitSettings(tx *docstore.Tx, uid string, p api.Patch) (row, error) {
	if e := s.checkAccount(tx, uid); e != nil {
		return nil, e
	}
	ref, user, err := get(tx, uid)
	if err != nil {
		return nil, err
	}
	patch, withdrawn, err := settingsPatch(user, p)
	if err != nil {
		return nil, err
	}
	pending := user[scrubJob]
	if withdrawn {
		if err = s.retract(tx, uid, user, patch); err != nil {
			return nil, err
		}
		if user[revokedLinks] == true || pyvalue.Truthy(user[recurringIndex]) {
			if user[revokedLinks] == true {
				patch[revokedLinks] = docstore.DeleteField
			}
			pending = row{"version": patch[privacyVersion], "cursor": nil, "ready_at": s.Clock.Now().UTC().Truncate(time.Microsecond), "trace_id": "-"}
			patch[scrubJob] = pending
		}
	}
	if len(user) == 0 {
		err = tx.Set(ref, patch)
	} else {
		err = tx.Update(ref, patch)
	}
	if err != nil {
		return nil, err
	}
	return object(pending), dirtyHome(tx, uid)
}

func settingsPatch(user row, p api.Patch) (row, bool, error) {
	version, ok := user[privacyVersion].(int64)
	if _, exists := user[privacyVersion]; exists && !ok {
		return nil, false, api.ErrStale
	}
	patch := row{privacyVersion: version + 1}
	if p.SpeakerTagPromptsEnabled != nil {
		patch[prompts] = *p.SpeakerTagPromptsEnabled
	}
	saved, exists := user[profiles]
	if p.SaveOtherVoiceProfiles != nil {
		saved, exists = *p.SaveOtherVoiceProfiles, true
		patch[profiles] = saved
	}
	cloud, hasCloud := user["private_cloud_sync_enabled"]
	return patch, (hasCloud && cloud != true) || (exists && saved != true), nil
}

func (s *Store) retract(tx *docstore.Tx, uid string, user, patch row) error {
	people, err := indexedPeople(tx, uid, user)
	if err != nil {
		return err
	}
	patch["speaker_auto_enroll_people"] = []string{}
	patch["speaker_auto_enroll_authority"] = row{}
	index := object(user[recurringIndex])
	if len(index) > 25 || len(index) == 0 && pyvalue.Truthy(user[recurringIndex]) {
		return api.ErrStale
	}
	for vid := range index {
		ref, e := docstore.Doc("users", uid, recurringIndex, vid)
		if e != nil {
			return e
		}
		if e = tx.Delete(ref); e != nil {
			return e
		}
		patch[recurringIndex] = nil
	}
	for _, ref := range people {
		if e := tx.Update(ref, row{"speaker_auto_enroll_pool": docstore.DeleteField, "updated_at": s.Clock.Now()}); e != nil {
			return e
		}
	}
	if len(people) == 0 {
		return nil
	}
	gen, e := docstore.Doc("users", uid, "people_meta", "generation")
	if e != nil {
		return e
	}
	return tx.IncrementCounters(gen, row{"generation": int64(len(people))})
}

func dirtyHome(tx *docstore.Tx, uid string) error {
	ref, err := docstore.Doc("users", uid, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	epoch, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	return tx.Merge(ref, row{"generation": strings.ReplaceAll(generation.String(), "-", ""), "policy_epoch": strings.ReplaceAll(epoch.String(), "-", ""), "ready": false, "policy_dirty": true})
}

func indexedPeople(tx *docstore.Tx, uid string, user row) ([]docstore.Ref, error) {
	var people []docstore.Ref
	ids := array(user["speaker_auto_enroll_people"])
	if ids == nil && pyvalue.Truthy(user["speaker_auto_enroll_people"]) {
		return nil, api.ErrStale
	}
	for _, pid := range ids {
		ref, e := docstore.Doc("users", uid, "people", str(pid))
		if e != nil {
			return nil, e
		}
		var person row
		ok, e := tx.Get(ref, &person)
		if e != nil {
			return nil, e
		}
		if ok {
			people = append(people, ref)
		}
	}
	return people, nil
}

func (s *Store) checkAccount(tx *docstore.Tx, uid string) error {
	gate, err := docstore.Doc("legal_hold_deletion_gates", uid)
	if err != nil {
		return err
	}
	var lock row
	if ok, e := tx.Get(gate, &lock); e != nil {
		return e
	} else if ok && (s.CheckGate == nil || s.CheckGate(lock, uid, s.Clock.Now()) != nil) {
		return api.ErrWriteGate
	}
	return nil
}

// scrubRecurring uses projected pages only for discovery. Every write
// rechecks the exact job, current consent and transcript in one transaction.
func (s *Store) scrubRecurring(ctx context.Context, c apix.Call, job row) error {
	uid := c.Tenant()
	scan := docstore.GroupScan{Collection: "conversations", Fields: []string{"id"}, Limit: 100}
	cursor, ok := job["cursor"]
	if !ok {
		return api.ErrStale
	}
	if cursor != nil {
		id, valid := cursor.(string)
		if !valid {
			return api.ErrStale
		}
		if _, err := docstore.Doc("users", uid, "conversations", id); err != nil {
			return err
		}
		scan.AfterPath = "users/" + uid + "/conversations/" + id
	}
	for {
		page, err := s.Docs.ScanTenantChildrenUnfenced(ctx, c, scan)
		if err != nil {
			return err
		}
		for _, doc := range page {
			current, e := s.scrubStep(ctx, c, job, path.Base(doc.Path))
			if e != nil || !current {
				return e
			}
			scan.AfterPath = doc.Path
		}
		if len(page) < scan.Limit {
			_, err = s.scrubStep(ctx, c, job, "")
			return err
		}
	}
}

func (s *Store) scrubStep(ctx context.Context, c apix.Call, job row, cid string) (bool, error) {
	uid := c.Tenant()
	var current bool
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		if e := s.checkAccount(tx, uid); e != nil {
			return e
		}
		ref, e := docstore.Doc("users", uid)
		if e != nil {
			return e
		}
		var owner row
		if _, e = tx.Get(ref, &owner); e != nil {
			return e
		}
		current = maps.EqualFunc(object(owner[scrubJob]), job, sameCheckpointField)
		if !current {
			return nil
		}
		if cid == "" {
			return tx.Update(ref, row{scrubJob: docstore.DeleteField})
		}
		return s.Scrub(tx, uid, cid, owner)
	})
	return current, err
}

func sameCheckpointField(a, b any) bool {
	switch v := a.(type) {
	case time.Time:
		t, ok := b.(time.Time)
		return ok && v.Equal(t)
	case string, int64, nil:
		return a == b
	}
	return false
}

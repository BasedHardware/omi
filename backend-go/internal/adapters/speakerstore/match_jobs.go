package speakerstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The initial person projection happens even if the caller has no paid plan.
func (s *Store) matchJob(ctx context.Context, c apix.Call, p fields) (fields, error) {
	if !truthy(p["voice_learning_job"]) {
		return p, nil
	}
	uid := c.Tenant()
	var result fields
	err := s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var e error
		result, e = s.ProjectLearning(tx, uid, p)
		return e
	})
	return result, err
}

func (h *history) noteJob(person fields) error {
	raw := person["voice_learning_job"]
	job := fieldMap(raw)
	if job == nil && truthy(raw) {
		return speakers.ErrInvalidState
	}
	cid := field[string](job, "conversation_id")
	if cid != "" && truthy(job["job_id"]) {
		h.jobs[cid] = true
	}
	return nil
}

// get_people shares the projected ledger across everyone in a conversation.
// Reuse the complete people scan from this transaction, including dismissed
// rows for the authority checks. Finish all reads before staging any writes.
func (s *Store) finishLearning(tx *docstore.Tx, uid string, now time.Time, h history) error {
	var owner fields
	pending := map[docstore.Ref]fields{}
	for cid := range h.jobs {
		ref, err := docstore.Doc("users", uid, "speaker_learning_jobs", cid)
		if err != nil {
			continue
		}
		var ledger fields
		if _, err = tx.Get(ref, &ledger); err != nil {
			return err
		}
		jobs := fieldMap(ledger["jobs"])
		if len(jobs) == 0 {
			continue
		}
		state := learningState{people: h.people, jobs: jobs}
		changed, err := s.finishLedger(tx, uid, cid, now, &owner, &state)
		if err != nil {
			return err
		}
		if changed {
			trimJobs(jobs)
			pending[ref] = fields{"jobs": jobs}
		}
	}
	for ref, doc := range pending {
		if err := tx.Set(ref, doc); err != nil {
			return err
		}
	}
	return nil
}

func loadMatchAuthority(tx *docstore.Tx, uid, cid string, owner *fields, state *learningState) error {
	if *owner == nil {
		ref, err := docstore.Doc("users", uid)
		if err != nil {
			return err
		}
		*owner = fields{}
		if _, err = tx.Get(ref, owner); err != nil {
			return err
		}
	}
	state.user = *owner
	ref, err := docstore.Doc("users", uid, conversations, cid)
	if err != nil {
		return err
	}
	state.source = fields{}
	_, err = tx.Get(ref, &state.source)
	return err
}

func (s *Store) finishLedger(tx *docstore.Tx, uid, cid string, now time.Time, owner *fields, state *learningState) (bool, error) {
	changed := trimJobs(state.jobs)

	for _, raw := range state.jobs {
		job := fieldMap(raw)
		if job["state"] == "terminal" {
			continue
		}
		if state.source == nil {
			if err := loadMatchAuthority(tx, uid, cid, owner, state); err != nil {
				return false, err
			}
		}
		outcome, e := s.jobOutcome(tx, uid, cid, state, job, now)
		if e != nil {
			if errors.Is(e, speakers.ErrInvalidState) {
				return false, nil
			}
			return false, e
		}
		if outcome != "" {
			job["state"], job["last_outcome"] = "terminal", outcome
			job["next_attempt_at"], job["lease_token"], job["lease_until"] = nil, nil, nil
			changed = true
		}
	}
	return changed, nil
}

package speakerstore

import (
	"errors"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ProjectLearning mirrors project_person_learning on a name hit and sample
// expansion. Those two reads can also finish revoked or exhausted jobs.
func (s *Store) ProjectLearning(tx *docstore.Tx, owner string, person map[string]any) (map[string]any, error) {
	return s.projectLearning(tx, owner, person, map[string]fields{})
}

func (s *Store) projectLearning(tx *docstore.Tx, owner string, person fields, people map[string]fields) (fields, error) {
	pointer, ok := person["voice_learning_job"].(fields)
	if !ok && truthy(person["voice_learning_job"]) {
		return nil, speakers.ErrInvalidState
	}
	cid, jid := field[string](pointer, "conversation_id"), field[string](pointer, "job_id")
	if cid == "" || jid == "" {
		if person["voice_learning_state"] == "pending" {
			person["voice_learning_state"] = "unknown"
		}
		if person["voice_learning_state"] != "needs_more_speech" {
			person["voice_needed_seconds"] = nil
		}
		return s.projectEnrollment(tx, owner, person, nil)
	}

	ref, err := docstore.Doc("users", owner, "speaker_learning_jobs", cid)
	if err != nil {
		return nil, speakers.ErrInvalidState
	}
	now := s.Clock.Now().UTC()
	ledgerState, err := s.reconcile(tx, ref, owner, cid, now, people)
	if err != nil {
		if !errors.Is(err, speakers.ErrInvalidState) {
			return nil, err
		}
		// An unreadable ledger falls back to the original row without any edits.
		ledgerState = learningState{}
	}
	return s.projectEnrollment(tx, owner, ledgerState.project(person, cid, jid), ledgerState.user)
}

// Reuse the authority read during reconciliation, which may have already
// staged ledger writes. A person without a job still needs owner consent.
func (s *Store) projectEnrollment(tx *docstore.Tx, owner string, person, user fields) (fields, error) {
	if s.DisableAutoEnroll || !truthy(person["speaker_auto_enroll_pool"]) {
		return person, nil
	}
	if user == nil {
		ref, err := docstore.Doc("users", owner)
		if err != nil {
			return nil, err
		}
		if _, err = tx.Get(ref, &user); err != nil {
			return nil, err
		}
	}
	if _, enrolled, err := s.resolveVoiceprint(owner, person, user, s.Clock.Now()); err == nil && enrolled {
		delete(person, "speaker_embedding")
		person["voice_readiness"], person["voice_learning_state"] = "ready", "learned"
	}
	return person, nil
}

func (s *Store) reconcile(tx *docstore.Tx, ref docstore.Ref, owner, cid string, now time.Time, people map[string]fields) (learningState, error) {
	var ledger fields
	if _, readErr := tx.Get(ref, &ledger); readErr != nil {
		return learningState{}, readErr
	}
	jobs, valid := ledger["jobs"].(fields)
	if !valid && truthy(ledger["jobs"]) {
		return learningState{}, speakers.ErrInvalidState
	}
	changed := trimJobs(jobs)
	state, readErr := readLearning(tx, owner, cid, jobs, people)
	if readErr != nil {
		return learningState{}, readErr
	}

	for _, raw := range jobs {
		job := fieldMap(raw)
		if job["state"] == "terminal" {
			continue
		}
		outcome, checkErr := s.jobOutcome(tx, owner, cid, &state, job, now)
		if checkErr != nil {
			return learningState{}, checkErr
		}
		if outcome != "" {
			job["state"], job["last_outcome"] = "terminal", outcome
			job["next_attempt_at"], job["lease_token"], job["lease_until"] = nil, nil, nil
			changed = true
		}
	}
	if changed {
		trimJobs(jobs)
		return state, tx.Set(ref, fields{"jobs": jobs})
	}
	return state, nil
}

type learningState struct {
	jobs, source, user fields
	people             map[string]fields
	segments           []any
}

func fieldMap(value any) fields {
	m, ok := value.(fields)
	if !ok {
		return nil
	}
	return m
}

func readLearning(tx *docstore.Tx, owner, cid string, jobs fields, people map[string]fields) (learningState, error) {
	w := learningState{jobs: jobs, people: people}
	get := func(path ...string) (fields, error) {
		ref, err := docstore.Doc("users", owner, path...)
		if err != nil {
			return nil, err
		}
		var data fields
		_, err = tx.Get(ref, &data)
		return data, err
	}
	var err error
	if w.source, err = get(conversations, cid); err != nil {
		return w, err
	}
	if w.user, err = get(); err != nil {
		return w, err
	}
	if w.user == nil {
		w.user = fields{}
	}
	for _, raw := range jobs {
		job := fieldMap(raw)
		id := field[string](job, "person_id")
		if _, seen := w.people[id]; seen || job["target"] != "person" || id == "" {
			continue
		}
		if w.people[id], err = get("people", id); err != nil {
			return w, err
		}
	}
	return w, nil
}

func trimJobs(jobs fields) bool {
	initial := len(jobs)
	for k, raw := range jobs {
		if fieldMap(raw) == nil {
			delete(jobs, k)
		}
	}
	for len(jobs) > 32 || jobMapSize(fields{"jobs": jobs}) > 256<<10 {
		var victim string
		for _, key := range slices.Sorted(maps.Keys(jobs)) {
			job, old := field[fields](jobs, key), field[fields](jobs, victim)
			terminal, prior := job["state"] == "terminal", old["state"] == "terminal"
			if victim == "" || terminal && !prior || terminal == prior && timestamp(job["created_at"]).Before(timestamp(old["created_at"])) {
				victim = key
			}
		}
		delete(jobs, victim)
	}
	return len(jobs) != initial
}

func (w learningState) project(person fields, cid, jid string) fields {
	id := field[string](person, "id")
	if fresh := w.people[id]; len(fresh) > 0 {
		person = fresh
		if _, exists := person["id"]; !exists {
			person["id"] = id
		}
	}
	pointer := field[fields](person, "voice_learning_job")
	job := field[fields](w.jobs, jid)
	if pointer["conversation_id"] != cid || pointer["job_id"] != jid || job["target"] != "person" || job["person_id"] != id {
		job = nil
	}
	state := "unknown"
	switch {
	case disabledLearning(w.user):
		state = "disabled"
	case voiceReadiness(person) == "ready":
		state = "learned"
	case job != nil && job["state"] != "terminal":
		state = "pending"
	case job["last_outcome"] == "disabled":
		state = "disabled"
	case job["last_outcome"] == "insufficient_speech":
		state = "needs_more_speech"
	}
	person["voice_learning_state"] = state
	if state != "needs_more_speech" {
		person["voice_needed_seconds"] = nil
	}
	return person
}

func disabledLearning(user fields) bool {
	v, exists := user["save_other_voice_profiles"]
	return exists && !truthy(v)
}

func (s *Store) jobOutcome(tx *docstore.Tx, uid, cid string, w *learningState, job fields, now time.Time) (string, error) {
	switch {
	case len(w.source) == 0 || truthy(w.source["deleted"]):
		return "deleted", nil
	case truthy(w.source["is_locked"]):
		return "locked", nil
	case truthy(w.source["discarded"]):
		return "discarded", nil
	}
	person := w.people[field[string](job, "person_id")]
	if job["target"] == "person" {
		if person == nil {
			return "deleted", nil
		}
		if disabledLearning(w.user) {
			return "disabled", nil
		}
	}
	allowed, err := s.teachingAllowed(tx, uid, cid, w, job)
	if err != nil {
		return "", err
	}
	if !allowed {
		return "superseded", nil
	}
	if s.alreadyStored(uid, person, w.user, job, now) {
		return "stored", nil
	}
	if job["state"] == "running" && timestamp(job["lease_until"]).After(now) {
		return "", nil
	}
	expires := timestamp(job["expires_at"])
	attempts, err := increment(job["attempts"])
	if err != nil {
		return "", err
	}
	if !expires.IsZero() && !expires.After(now) || attempts > 5 {
		return "exhausted", nil
	}
	return "", nil
}

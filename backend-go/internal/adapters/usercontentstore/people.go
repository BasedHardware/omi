package usercontentstore

import (
	"context"
	"errors"
	"strings"
	"time"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const people = "people"

func personScan() docstore.GroupScan {
	return docstore.GroupScan{Collection: people, Limit: 100, Fields: strings.Fields("id name created_at updated_at is_dismissed speech_samples speech_sample_transcripts speech_samples_version voice_readiness voice_learning_state voice_speech_seconds voice_needed_seconds pinned pinned_at confidence confidence_reasons labels_to_confirm last_labeled_at")}
}

// People lists active owner-scoped people.
func (s *Store) People(ctx context.Context, c apix.Call, options usercontent.PersonOptions) ([]usercontent.Record, bool, error) {
	var partial bool
	deadline := s.clock.Now().Add(20 * time.Second)
	var result []record
	owner := c.Tenant()
	var cacheKey string
	var fresh map[string]*personStats
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		partial = false
		fresh = nil
		cacheKey = ""
		var err error
		result, err = s.scanPeople(ctx, tx, owner)
		if err != nil {
			return err
		}
		if options.Stats && len(result) > 0 {
			var cached map[string]*personStats
			cacheKey, cached = s.peopleStats(ctx, owner)
			if cached != nil {
				applyStats(result, cached)
				return nil
			}
			fresh = map[string]*personStats{}
			partial, err = s.attachStats(ctx, tx, owner, result, fresh, deadline)
			return err
		}
		return nil
	})
	if err == nil && !partial && cacheKey != "" && fresh != nil {
		s.saveStats(ctx, owner, cacheKey, fresh)
	}
	if err == nil && options.Speech {
		for _, person := range result {
			if err = s.signSamples(ctx, c, person); err != nil {
				return nil, false, err
			}
		}
	}
	return result, partial, err
}

func (s *Store) scanPeople(ctx context.Context, tx docstore.TenantReadTx, owner string) ([]record, error) {
	result := []record{}
	jobs := map[string]record{}
	scan := personScan()
	scan.Fields = append(scan.Fields, "speaker_embedding", "label_evidence", "voice_learning_job")
	err := tx.StreamChildren(docstore.Stream{Collection: people, Fields: scan.Fields}, func(row docstore.ScanRow) (bool, error) {
		p, readErr := s.readPerson(ctx, tx, owner, jobs, row.Fields, documentID(row.Path))
		if errors.Is(readErr, usercontent.ErrMissing) {
			return false, nil
		}
		if readErr != nil {
			return false, readErr
		}
		result = append(result, p)
		return false, nil
	})
	return result, err
}

// Person reads one active person.
func (s *Store) Person(ctx context.Context, c apix.Call, id string, options usercontent.PersonOptions) (usercontent.Record, error) {
	var result record
	owner := c.Tenant()
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var row record
		exists, e := tx.Get([]string{people, id}, &row)
		if errors.Is(e, docstore.ErrPath) || e == nil && !exists {
			return usercontent.ErrMissing
		}
		if e != nil {
			return e
		}
		result, e = s.readPerson(ctx, tx, owner, map[string]record{}, row, id)
		return e
	})
	if err != nil {
		return nil, err
	}
	if options.Speech {
		err = s.signSamples(ctx, c, result)
	}
	return result, err
}

func (s *Store) readPerson(ctx context.Context, tx docstore.TenantReadTx, owner string, cache map[string]record, row record, id string) (record, error) {
	if row["is_dismissed"] == true {
		return nil, usercontent.ErrMissing
	}
	if s.PersonView == nil {
		return nil, usercontent.ErrUnavailable
	}
	pointer := storedField[record](row["voice_learning_job"])
	hasJob := pyvalue.Truthy(pointer["job_id"]) && pyvalue.Truthy(pointer["conversation_id"])
	if hasJob {
		// The ledger supersedes any state cached on the person.
		delete(row, "voice_learning_state")
	} else {
		delete(row, "voice_learning_job")
	}
	view, err := s.PersonView(row, id)
	if err != nil {
		return nil, usercontent.ErrMissing
	}
	if hasJob {
		state, readErr := s.learningState(ctx, tx, owner, cache, pointer, id, view["voice_readiness"] == "ready")
		if readErr != nil {
			return nil, readErr
		}
		view["voice_learning_state"] = state
	}
	if view["voice_learning_state"] != "needs_more_speech" {
		view["voice_needed_seconds"] = nil
	}
	return view, nil
}

// Resolve each referenced learning ledger once in the person snapshot.
// This read-only route projects the terminal outcome without closing jobs.
// Python owns the ledger transaction, including concurrent claims and trimming.
func (s *Store) learningState(ctx context.Context, tx docstore.TenantReadTx, owner string, cache map[string]record, pointer record, id string, ready bool) (string, error) {
	conversation, ok := pointer["conversation_id"].(string)
	jobID, valid := pointer["job_id"].(string)
	if !ok || !valid || !docstore.StorableID(conversation) || jobID == "" {
		return "unknown", nil
	}
	if _, read := cache[""]; !read {
		var user record
		if _, err := tx.Get(nil, &user); err != nil {
			return "", err
		}
		cache[""] = user
	}
	if value, set := cache[""]["save_other_voice_profiles"]; set && !pyvalue.Truthy(value) {
		return "disabled", nil
	}
	// Only the current setting overrides a usable profile. A terminal
	// "disabled" outcome may belong to an earlier setting.
	if ready {
		return "learned", nil
	}
	if _, read := cache[conversation]; !read {
		var ledger record
		if _, err := tx.Get([]string{"speaker_learning_jobs", conversation}, &ledger); err != nil {
			return "", err
		}
		cache[conversation] = ledger
	}
	jobs := storedField[record](cache[conversation]["jobs"])
	job := storedField[record](jobs[jobID])
	if job["target"] != "person" || job["person_id"] != id {
		return "unknown", nil
	}
	if job["state"] != "terminal" {
		if !exhausted(job, s.clock.Now()) && s.canTeach(ctx, tx, owner, conversation, id, job) {
			return "pending", nil
		}
		return "unknown", nil
	}
	return terminalState(job), nil
}

func terminalState(job record) string {
	switch job["last_outcome"] {
	case "disabled":
		return "disabled"
	case "insufficient_speech":
		return "needs_more_speech"
	}
	return "unknown"
}

func (s *Store) signSamples(ctx context.Context, c apix.Call, person record) error {
	paths, ok := person["speech_samples"].([]string)
	if !ok || len(paths) == 0 {
		return nil
	}
	if s.SampleURLs == nil {
		person["speech_samples"] = []string{}
		return nil
	}
	urls, err := s.SampleURLs(ctx, c, paths)
	if err != nil {
		return err
	}
	person["speech_samples"] = urls
	return nil
}

func personProjection(row record, id string, signSamples bool) record {
	name, ok := row["name"].(string)
	if !ok || row["is_dismissed"] == true {
		return nil
	}
	if stored, ok := row["id"].(string); ok {
		id = stored
	}
	result := record{"id": id, "name": name, "speech_samples": []string{}, "speech_samples_version": 3, "voice_readiness": "unknown", "voice_learning_state": "unknown", "pinned": false, "confidence": "unknown", "confidence_reasons": []record{}}
	for key := range strings.FieldsSeq("speech_samples_version voice_readiness voice_learning_state pinned confidence confidence_reasons") {
		if value, ok := row[key]; ok && value != nil {
			result[key] = value
		}
	}
	for key := range strings.FieldsSeq("created_at updated_at speech_sample_transcripts voice_speech_seconds voice_needed_seconds pinned_at labels_to_confirm last_labeled_at conversation_count last_heard_at talk_seconds auto_conversation_count") {
		result[key] = row[key]
	}
	if samples, ok := row["speech_samples"].([]any); ok {
		if len(samples) == 0 && result["voice_readiness"] == "unknown" {
			result["voice_readiness"] = "not_learned"
		}
		if !signSamples {
			result["speech_samples"] = samples
		}
	}
	if result["voice_readiness"] == "ready" && result["voice_learning_state"] != "disabled" {
		result["voice_learning_state"] = "learned"
	}
	return result
}

// CreatePerson reuses an active name match or creates a person and bumps the generation.
func (s *Store) CreatePerson(ctx context.Context, c apix.Call, name string) (usercontent.Record, error) {
	owner := c.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	id := s.newID()
	ref, err := child(owner, people, id)
	if err != nil {
		return nil, err
	}
	now := s.clock.Now().UTC()
	var result record
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		scan := personScan()
		scan.Filters = []docstore.Filter{{Field: "name", Operator: "==", Value: name}}
		match, lookupErr := findPerson(tx, parent, scan, func(string) bool { return true })
		if lookupErr != nil && !errors.Is(lookupErr, usercontent.ErrMissing) {
			return lookupErr
		}
		if match == nil && normalizeAlias(name) != "" {
			fold := cases.Fold()
			wanted := fold.String(normalizeAlias(name))
			match, lookupErr = findPerson(tx, parent, personScan(), func(stored string) bool { return fold.String(normalizeAlias(stored)) == wanted })
			if lookupErr != nil && !errors.Is(lookupErr, usercontent.ErrMissing) {
				return lookupErr
			}
		}
		if match != nil {
			result = match
			return nil
		}
		row := record{"id": id, "name": name, "created_at": now, "updated_at": now, "is_user_created": true, "revision": 1}
		result = personProjection(row, id, false)
		if writeErr := tx.Create(ref, row); writeErr != nil {
			return writeErr
		}
		return bumpPeople(tx, owner)
	})
	return result, err
}

func findPerson(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, matches func(string) bool) (record, error) {
	for {
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			name, ok := row.Fields["name"].(string)
			if ok && matches(name) {
				if person := personProjection(row.Fields, documentID(row.Path), false); person != nil {
					return person, nil
				}
			}
		}
		if len(rows) < scan.Limit {
			return nil, usercontent.ErrMissing
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

func normalizeAlias(raw any) string {
	value, ok := raw.(string)
	if !ok {
		return ""
	}
	normalized := strings.Join(strings.Fields(value), " ")
	if utf8.RuneCountInString(normalized) > 128 {
		return ""
	}
	return normalized
}

// RenamePerson retains bounded aliases and updates the people generation.
func (s *Store) RenamePerson(ctx context.Context, c apix.Call, id, name string) error {
	owner := c.Tenant()
	ref, err := child(owner, people, id)
	if err != nil {
		return err
	}
	normalized := normalizeAlias(name)
	if normalized == "" {
		return usercontent.ErrMissing
	}
	now := s.clock.Now().UTC()
	return s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		row, err := get(tx, ref)
		if err != nil {
			return err
		}
		if err := tx.Update(ref, record{"name": normalized, "aliases": renameAliases(row, normalized), "updated_at": now, "is_user_created": true}); err != nil {
			return err
		}
		return bumpPeople(tx, owner)
	})
}

func renameAliases(row record, name string) []string {
	fold := cases.Fold()
	seen := map[string]bool{fold.String(name): true}
	raw, ok := row["aliases"].([]any)
	if !ok {
		raw = nil
	}
	aliases := []string{}
	for _, value := range append(raw, row["name"]) {
		alias := normalizeAlias(value)
		key := fold.String(alias)
		if alias != "" && !seen[key] {
			aliases = append(aliases, alias)
			seen[key] = true
		}
	}
	return aliases[max(0, len(aliases)-24):]
}

func bumpPeople(tx *docstore.Tx, owner string) error {
	ref, err := child(owner, "people_meta", "generation")
	if err != nil {
		return err
	}
	return tx.IncrementCounters(ref, record{"generation": int64(1)})
}

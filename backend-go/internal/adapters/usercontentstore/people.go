package usercontentstore

import (
	"context"
	"errors"
	"strings"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const people = "people"

func personScan() docstore.GroupScan {
	return docstore.GroupScan{Collection: people, Limit: 100, Fields: strings.Fields("id name created_at updated_at is_dismissed speech_samples speech_sample_transcripts speech_samples_version voice_readiness voice_learning_state voice_speech_seconds voice_needed_seconds pinned pinned_at confidence confidence_reasons labels_to_confirm last_labeled_at")}
}

// People lists active owner-scoped people.
func (s *Store) People(ctx context.Context, c apix.Call, options usercontent.PersonOptions) ([]usercontent.Record, error) {
	owner := c.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	var result []record
	err = s.docs.FencedRead(ctx, c, owner, func(tx *docstore.Tx) error {
		result = []record{}
		scan := personScan()
		for {
			rows, scanErr := tx.ScanChildren(parent, scan)
			if scanErr != nil {
				return scanErr
			}
			for _, row := range rows {
				p := personProjection(row.Fields, documentID(row.Path), options.Speech)
				if p != nil {
					result = append(result, p)
				}
			}
			if len(rows) < scan.Limit {
				break
			}
			scan.AfterPath = rows[len(rows)-1].Path
		}
		if options.Stats && len(result) > 0 {
			return attachStats(tx, parent, result)
		}
		return nil
	})
	return result, err
}

// Person reads one active person.
func (s *Store) Person(ctx context.Context, c apix.Call, id string, options usercontent.PersonOptions) (usercontent.Record, error) {
	row, err := s.readChild(ctx, c, c.Tenant(), people, id)
	if err != nil {
		return nil, err
	}
	result := personProjection(row, id, options.Speech)
	if result == nil {
		return nil, usercontent.ErrMissing
	}
	return result, nil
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

package speakerstore

import (
	"context"
	"errors"
	"io/fs"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// DeleteAdditional checks the legacy recording exists before deleting it.
func (p *Profile) DeleteAdditional(ctx context.Context, c apix.Call, file string, allowed func(context.Context, apix.Call) error) error {
	if p.objects == nil {
		return speakers.ErrInvalidState
	}
	if err := c.Err(); err != nil {
		return err
	}
	path := c.Tenant() + "/additional_profile_recordings/" + file
	exists, err := p.objects.Exists(ctx, path)
	if err != nil || !exists {
		return err
	}
	if err = allowed(ctx, c); err != nil {
		return err
	}
	return p.objects.Delete(ctx, path)
}

func ownSample(owner, id, name string) bool {
	relative, ok := strings.CutPrefix(name, owner+"/people_profiles/"+id+"/")
	return ok && relative != "." && fs.ValidPath(relative) && !strings.Contains(relative, `\`)
}

// DeletePaths attempts every owned object. A missing object counts as
// deleted, so an interrupted request can repeat the entire list.
func (p *Profile) DeletePaths(ctx context.Context, c apix.Call, id string, paths []string, allowed func(context.Context, apix.Call) error) error {
	owner := c.Tenant()
	return p.deleteMatching(ctx, c, paths, allowed, func(name string) bool { return ownSample(owner, id, name) })
}

func (p *Profile) deleteMatching(ctx context.Context, c apix.Call, paths []string, allowed func(context.Context, apix.Call) error, matches func(string) bool) error {
	var failed error
	for _, name := range paths {
		if !matches(name) {
			continue
		}
		if p.objects == nil {
			return speakers.ErrInvalidState
		}
		if err := c.Err(); err != nil {
			return err
		}
		if err := allowed(ctx, c); err != nil {
			return errors.Join(failed, err)
		}
		if err := p.objects.Delete(ctx, name); err != nil {
			failed = errors.Join(failed, err)
		}
	}
	return failed
}

// RetractProfile plans against a versioned snapshot. Storage calls stay
// outside retryable transactions. Until they finish, the original names
// and teaching source are the retry record.
func (s *Store) RetractProfile(ctx context.Context, c apix.Call, id, memory string, remove func(apix.Call, []string) error) error {
	person, version, err := s.activePerson(ctx, c, id)
	if err != nil {
		return err
	}
	ids, err := teachingIDs(person, memory)
	if err != nil || len(ids) == 0 {
		return err
	}
	update := fields{}
	paths, err := retract(person, memory, ids, update)
	if err != nil {
		return err
	}
	owner := c.Tenant()
	// Keep unowned names without carrying forward retracted voice evidence.
	owned := paths[:0]
	for _, name := range paths {
		if ownSample(owner, id, name) {
			owned = append(owned, name)
		} else {
			update["speech_samples"] = append(field[[]any](update, "speech_samples"), name)
		}
	}
	if err = remove(c, owned); err != nil {
		return err
	}
	ref, err := docstore.Doc("users", owner, "people", id)
	if err != nil {
		return err
	}
	gen, err := docstore.Doc("users", owner, "people_meta", "generation")
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		if gateErr := s.checkAccount(tx, owner); gateErr != nil {
			return gateErr
		}
		update["updated_at"] = s.Clock.Now().UTC()
		if writeErr := tx.UpdateAtVersion(ref, update, version); writeErr != nil {
			return writeErr
		}
		return tx.IncrementCounters(gen, fields{"generation": int64(1)})
	})
}

// Check contributions before deleting any pooled paths. An invalid entry
// makes the list of samples to retain unreliable.
func profileEntries(person fields) ([]any, error) {
	base := fieldMap(person["person_voice_base"])
	if base == nil && truthy(person["person_voice_base"]) {
		return nil, speakers.ErrInvalidState
	}
	if _, ok := base["samples"].([]any); !ok && truthy(base["samples"]) {
		return nil, speakers.ErrInvalidState
	}
	entries, err := sampleList(person, "person_voice_confirmations")
	if err != nil {
		return nil, err
	}
	for _, entry := range entries {
		if fieldMap(fieldMap(entry)["source"]) == nil {
			return nil, speakers.ErrInvalidState
		}
	}
	return entries, nil
}

func teachingIDs(person fields, memory string) (map[string]bool, error) {
	sources := []any{person["speech_sample_source"]}
	if person["person_voice_confirmations"] != nil {
		sources = []any{fieldMap(person["person_voice_base"])["source"]}
		entries, err := profileEntries(person)
		if err != nil {
			return nil, err
		}
		for _, v := range entries {
			sources = append(sources, fieldMap(v)["source"])
		}
	}
	ids := map[string]bool{}
	for _, raw := range sources {
		src := fieldMap(raw)
		if src == nil && truthy(raw) {
			return nil, speakers.ErrInvalidState
		}
		if src["conversation_id"] != memory {
			continue
		}
		for _, v := range field[[]any](src, "segment_ids") {
			if id, ok := v.(string); ok && id != "" {
				ids[id] = true
			}
		}
	}
	return ids, nil
}

func retractHeld(row fields, memory string, update fields) error {
	held := field[[]any](row, "held_voice_samples")
	if held == nil && truthy(row["held_voice_samples"]) {
		return speakers.ErrInvalidState
	}
	for _, item := range held {
		sample := fieldMap(item)
		if sample == nil || truthy(sample["source"]) && fieldMap(sample["source"]) == nil {
			return speakers.ErrInvalidState
		}
	}
	kept := slices.DeleteFunc(held, func(item any) bool { return fieldMap(fieldMap(item)["source"])["conversation_id"] == memory })
	if len(kept) != len(held) {
		update["held_voice_samples"] = kept
	}
	return nil
}

func retract(row fields, memory string, ids map[string]bool, update fields) ([]string, error) {
	matches := func(source fields) bool { return overlaps(source, memory, ids) }
	if err := retractHeld(row, memory, update); err != nil {
		return nil, err
	}
	switch {
	case row["person_voice_confirmations"] != nil:
		base := fieldMap(row["person_voice_base"])
		entries, err := profileEntries(row)
		if err != nil {
			return nil, err
		}
		remaining := slices.DeleteFunc(entries, func(item any) bool { return matches(fieldMap(fieldMap(item)["source"])) })
		if matches(fieldMap(base["source"])) {
			base = fields{}
		} else if len(remaining) == len(entries) {
			return nil, nil
		}
		if base == nil {
			base = fields{}
		}
		if err = rebuildProfile(base, remaining, update); err != nil {
			return nil, err
		}
	case matches(fieldMap(row["speech_sample_source"])):
		update["speech_samples"], update["speech_sample_transcripts"] = []any{}, []any{}
		update["speaker_embedding"], update["speech_sample_source"] = nil, nil
	default:
		return nil, nil
	}
	var paths []string
	for _, v := range field[[]any](row, "speech_samples") {
		if path, ok := v.(string); ok && !slices.Contains(field[[]any](update, "speech_samples"), any(path)) {
			paths = append(paths, path)
		}
	}
	return paths, nil
}

func overlaps(source fields, memory string, ids map[string]bool) bool {
	if source["conversation_id"] != memory {
		return false
	}
	for _, raw := range field[[]any](source, "segment_ids") {
		if id, ok := raw.(string); ok && ids[id] {
			return true
		}
	}
	return false
}

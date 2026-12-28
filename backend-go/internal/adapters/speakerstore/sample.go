package speakerstore

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// SampleAt resolves the requested index before the object delete.
func (s *Store) SampleAt(ctx context.Context, c apix.Call, id string, index int) (string, error) {
	row, _, err := s.activePerson(ctx, c, id)
	if err != nil {
		return "", err
	}
	if row == nil {
		return "", speakers.ErrPersonMissing
	}
	if index < 0 {
		return "", speakers.ErrSampleMissing
	}
	samples, err := sampleList(row, "speech_samples")
	if err != nil {
		return "", err
	}
	if index >= len(samples) {
		return "", speakers.ErrSampleMissing
	}
	path, ok := samples[index].(string)
	if !ok {
		return "", speakers.ErrInvalidState
	}
	// A legacy bare name is relative to the person. Never redirect a
	// different folder's object to a same-named file here.
	if strings.Contains(path, "/") && !ownSample(c.Tenant(), id, path) {
		return "", speakers.ErrSampleMissing
	}
	return path, nil
}

func sampleList(row fields, key string) ([]any, error) {
	v, present := row[key]
	if !present {
		return []any{}, nil
	}
	list, ok := v.([]any)
	if !ok {
		return nil, speakers.ErrInvalidState
	}
	return list, nil
}

// DeleteSample constructs the object name inside the requested person's directory.
func (p *Profile) DeleteSample(ctx context.Context, c apix.Call, id, name string, allowed func(context.Context, apix.Call) error) error {
	if p.objects == nil {
		return speakers.ErrInvalidState
	}
	if err := c.Err(); err != nil {
		return err
	}
	if !strings.Contains(name, "/") {
		name = c.Tenant() + "/people_profiles/" + id + "/" + name
	}
	if !docstore.StorableID(id) || !ownSample(c.Tenant(), id, name) {
		return speakers.ErrInvalidState
	}
	if err := allowed(ctx, c); err != nil {
		return err
	}
	return p.objects.Delete(ctx, name)
}

// RemoveSample looks up the path again in the current list, since indexes
// may have shifted while the object delete was in flight.
func (s *Store) RemoveSample(ctx context.Context, c apix.Call, id, path string) error {
	owner := c.Tenant()
	ref, err := docstore.Doc("users", owner, "people", id)
	if err != nil {
		return err
	}
	generation, err := docstore.Doc("users", owner, "people_meta", "generation")
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		if gateErr := s.checkAccount(tx, owner); gateErr != nil {
			return gateErr
		}
		var row fields
		found, readErr := tx.Get(ref, &row)
		if readErr != nil || !found {
			return readErr
		}
		update, updateErr := withoutSample(row, path)
		if updateErr != nil || len(update) == 0 {
			return updateErr
		}
		update["updated_at"] = s.Clock.Now().UTC()
		if writeErr := tx.Update(ref, update); writeErr != nil {
			return writeErr
		}
		return tx.IncrementCounters(generation, fields{"generation": int64(1)})
	})
}

// withoutSample is the row's update once the sample is gone, or empty when the row no longer lists it.
func withoutSample(row fields, path string) (fields, error) {
	samples, err := sampleList(row, "speech_samples")
	if err != nil {
		return nil, err
	}
	texts, err := sampleList(row, "speech_sample_transcripts")
	if err != nil {
		return nil, err
	}
	i := slices.Index(samples, any(path))
	if i < 0 {
		return fields{}, nil
	}
	if i < len(texts) {
		texts = slices.Delete(texts, i, i+1)
	}
	update := fields{"speech_samples": slices.Delete(samples, i, i+1), "speech_sample_transcripts": texts, "speech_sample_source": nil, "speaker_embedding": nil}
	if row["person_voice_confirmations"] != nil {
		if err = removeContribution(row, path, update); err != nil {
			return nil, err
		}
	}
	return update, nil
}

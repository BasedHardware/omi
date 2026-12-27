package speakerstore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Audio checks the main blob before consulting the URL cache.
func (p *Profile) Audio(ctx context.Context, call apix.Call) (*string, error) {
	exists, err := p.Exists(ctx, call)
	if err != nil || !exists {
		return nil, err
	}
	url, err := p.signed(ctx, call, call.Tenant()+"/speech_profile.wav")
	if err != nil {
		return nil, err
	}
	return &url, nil
}

// Additional lists only the owner's extra recordings in provider order.
func (p *Profile) Additional(ctx context.Context, call apix.Call) ([]string, error) {
	urls := []string{}
	if p.objects == nil || call.Err() != nil {
		return urls, call.Err()
	}
	prefix := call.Tenant() + "/additional_profile_recordings/"
	paths, err := p.objects.List(ctx, prefix)
	if err != nil {
		return nil, err
	}
	for _, path := range paths {
		if !strings.HasPrefix(path, prefix) {
			return nil, speakers.ErrInvalidState
		}
		url, err := p.signed(ctx, call, path)
		if err != nil {
			return nil, err
		}
		urls = append(urls, url)
	}
	return urls, nil
}

func (s *Store) activePerson(ctx context.Context, call apix.Call, id string) (fields, time.Time, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, "people", id)
	if err != nil {
		return nil, time.Time{}, err
	}
	var row fields
	var version time.Time
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		row = nil
		var raw fields
		var readErr error
		version, readErr = tx.GetVersion(ref, &raw)
		if readErr != nil || version.IsZero() || raw["is_dismissed"] == true {
			return readErr
		}
		if _, exists := raw["id"]; !exists {
			raw["id"] = id
		}
		row, readErr = s.projectLearning(tx, owner, raw, map[string]fields{id: raw})
		return readErr
	})
	return row, version, err
}

// SamplePaths reads a single active person's stored paths without listing GCS.
func (s *Store) SamplePaths(ctx context.Context, call apix.Call, id string) ([]string, error) {
	row, _, err := s.activePerson(ctx, call, id)
	if err != nil || !truthy(row["speech_samples"]) {
		return nil, err
	}
	samples, ok := row["speech_samples"].([]any)
	if !ok {
		return nil, speakers.ErrInvalidState
	}
	paths := make([]string, 0, len(samples))
	for _, v := range samples {
		path, ok := v.(string)
		if !ok {
			return nil, speakers.ErrInvalidState
		}
		if ownSample(call.Tenant(), id, path) {
			paths = append(paths, path)
		}
	}
	return paths, nil
}

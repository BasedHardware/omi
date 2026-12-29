package speakerstore

import (
	"context"
	"errors"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Objects provides access to the configured speech-profiles bucket.
type Objects interface {
	Delete(context.Context, string) error
	Exists(context.Context, string) (bool, error)
	List(context.Context, string) ([]string, error)
	SignGET(context.Context, string, time.Duration) (string, error)
}

// Profile reads the profile metadata with the shared Python Redis keys.
type Profile struct {
	objects       Objects
	SampleSkipped func()
	cache         *redisx.Client
}

// NewProfile creates the S4 adapter. Nil objects denotes an unconfigured bucket.
func NewProfile(objects Objects, cache *redisx.Client) *Profile {
	return &Profile{objects: objects, cache: cache}
}

// Exists checks only the main object, even when other samples remain.
func (p *Profile) Exists(ctx context.Context, call apix.Call) (bool, error) {
	if p.objects == nil || call.Err() != nil {
		return false, call.Err()
	}
	return p.objects.Exists(ctx, call.Tenant()+"/speech_profile.wav")
}

const signatureTTL = time.Hour

// Status checks existence, reads the duration, signs each sample, then gets the profile URL.
func (p *Profile) Status(ctx context.Context, call apix.Call) (speakers.SpeechStatus, error) {
	var result speakers.SpeechStatus
	if p.objects == nil {
		return result, nil
	}
	if p.cache == nil {
		return result, errors.New("speakerstore: profile cache unavailable")
	}
	if err := call.Err(); err != nil {
		return result, err
	}
	owner := call.Tenant()
	path := owner + "/speech_profile.wav"
	hasProfile, err := p.objects.Exists(ctx, path)
	if err != nil {
		return result, err
	}
	result.HasProfile = hasProfile
	if hasProfile {
		result.DurationSeconds = apix.Float(p.duration(ctx, owner))
	}
	result.SampleCount, err = p.signedSampleCount(ctx, call, owner)
	if err != nil {
		return result, err
	}
	existsForURL, err := p.objects.Exists(ctx, path)
	if err != nil || !existsForURL {
		return result, err
	}
	url, err := p.signed(ctx, call, path)
	result.URL = &url
	return result, err
}

func (p *Profile) duration(ctx context.Context, owner string) float64 {
	value, err := p.cache.Do(ctx, "GET", "users:"+owner+":speech_profile_duration")
	if err != nil {
		return 0
	}
	seconds, err := strconv.ParseFloat(strings.TrimSpace(value.Str), 64)
	if err != nil {
		return 0
	}
	return seconds
}

// Status warms the shared URL cache for every sample, but only returns
// the count. Avoid retaining a second list of signed URLs for the request.
func (p *Profile) signedSampleCount(ctx context.Context, call apix.Call, owner string) (int, error) {
	prefix := owner + "/additional_profile_recordings/"
	paths, err := p.objects.List(ctx, prefix)
	if err != nil {
		return 0, err
	}
	for _, path := range paths {
		if !strings.HasPrefix(path, prefix) {
			return 0, errors.New("speakerstore: unexpected sample prefix")
		}
		if _, err := p.signed(ctx, call, path); err != nil {
			return 0, err
		}
	}
	return len(paths), nil
}

func (p *Profile) signed(ctx context.Context, call apix.Call, path string) (string, error) {
	if err := call.Err(); err != nil {
		return "", err
	}
	key := "urls:" + path
	value, err := p.cache.Do(ctx, "GET", key)
	if err != nil {
		return "", err
	}
	if value.Str != "" {
		if !utf8.ValidString(value.Str) {
			return "", errors.New("speakerstore: invalid cached URL encoding")
		}
		ttl, ttlErr := p.cache.Do(ctx, "TTL", key)
		if ttlErr != nil {
			return "", ttlErr
		}
		if ttl.Int >= int64(signatureTTL/time.Second)/4 {
			return value.Str, nil
		}
	}
	signed, err := p.objects.SignGET(ctx, path, signatureTTL)
	if err != nil {
		return "", err
	}
	if err := call.Err(); err != nil {
		return "", err
	}
	// The cache expires one second before the URL. Python ignores capacity,
	// authentication and connectivity failures, but propagates other rejections.
	_, cacheErr := p.cache.Do(ctx, "SET", key, signed, "EX", strconv.FormatInt(int64(signatureTTL/time.Second)-1, 10))
	if cacheErr != nil && !cacheWriteFailOpen(cacheErr) {
		return "", cacheErr
	}
	return signed, nil
}

func cacheWriteFailOpen(err error) bool {
	failure, ok := errors.AsType[*redisx.CallError](err)
	if !ok {
		return false
	}
	if failure.Kind == redisx.KindTransient {
		return true
	}
	switch failure.Code {
	case "OOM", "NOAUTH", "WRONGPASS", "LOADING":
		return true
	default:
		return false
	}
}

// SampleURLs signs stored samples in their original order without listing objects.
func (p *Profile) SampleURLs(ctx context.Context, call apix.Call, id string, paths []string) ([]string, error) {
	urls := []string{}
	if p.objects == nil {
		return urls, nil
	}
	for _, path := range paths {
		if !docstore.StorableID(id) || !ownSample(call.Tenant(), id, path) {
			if p.SampleSkipped != nil {
				p.SampleSkipped()
			}
			continue
		}
		url, err := p.signed(ctx, call, path)
		if err != nil {
			return nil, err
		}
		urls = append(urls, url)
	}
	return urls, nil
}

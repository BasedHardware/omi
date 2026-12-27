package speakerstore

import (
	"context"
	"errors"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type fakeObjects struct {
	profile            bool
	samples            []string
	failure            string
	calls              []string
	existenceCallCount int
}

func (f *fakeObjects) Exists(_ context.Context, path string) (bool, error) {
	f.calls = append(f.calls, "exists "+path)
	f.existenceCallCount++
	if f.failure == "exists" || (f.failure == "exists_url" && f.existenceCallCount == 2) {
		return false, errors.New("object lookup failed")
	}
	return f.profile, nil
}

func (f *fakeObjects) List(_ context.Context, prefix string) ([]string, error) {
	f.calls = append(f.calls, "list "+prefix)
	if f.failure == "list" {
		return nil, errors.New("object list failed")
	}
	return slices.Clone(f.samples), nil
}

func (f *fakeObjects) SignGET(_ context.Context, path string, ttl time.Duration) (string, error) {
	f.calls = append(f.calls, "sign "+path)
	if f.failure == "sign" || ttl != time.Hour {
		return "", errors.New("object signing failed")
	}
	return "https://fixture.invalid/" + path, nil
}

func redisCommand(t *testing.T, c *redisx.Client, args ...string) redisx.Value {
	t.Helper()
	value, err := c.Do(t.Context(), args...)
	if err != nil {
		t.Fatal(err)
	}
	return value
}

func TestProfileNoBucket(t *testing.T) {
	status, err := NewProfile(nil, nil).Status(t.Context(), apitest.CallForTest(t, owner))
	if err != nil || status.HasProfile || status.URL != nil || status.DurationSeconds != 0 || status.SampleCount != 0 {
		t.Fatalf("status with no bucket = %+v (%v)", status, err)
	}
}

func TestProfileReadsSharedCacheAndSignsOnlyMisses(t *testing.T) {
	cache := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-speakers-")
	call := apitest.CallForTest(t, uid)
	profilePath := uid + "/speech_profile.wav"
	prefix := uid + "/additional_profile_recordings/"
	a, b, c := prefix+"a", prefix+"b", prefix+"c"
	redisCommand(t, cache, "SET", "users:"+uid+":speech_profile_duration", "15.5")
	redisCommand(t, cache, "SET", "urls:"+a, "https://cached.invalid/a", "EX", "1800")
	objects := &fakeObjects{profile: true, samples: []string{a, b, c}}
	profile := NewProfile(objects, cache)
	status, err := profile.Status(t.Context(), call)
	if err != nil || !status.HasProfile || status.DurationSeconds != 15.5 || status.SampleCount != 3 ||
		status.URL == nil || *status.URL != "https://fixture.invalid/"+profilePath {
		t.Fatalf("profile status = %+v (%v)", status, err)
	}
	want := []string{"exists " + profilePath, "list " + prefix, "sign " + b, "sign " + c, "exists " + profilePath, "sign " + profilePath}
	if !slices.Equal(objects.calls, want) {
		t.Fatalf("GCS and IAM calls = %v, want %v", objects.calls, want)
	}
	if ttl := redisCommand(t, cache, "TTL", "users:"+uid+":speech_profile_duration").Int; ttl != -1 {
		t.Fatalf("duration TTL = %d, want persistent", ttl)
	}
	for _, path := range []string{b, c, profilePath} {
		got := redisCommand(t, cache, "GET", "urls:"+path).Str
		ttl := redisCommand(t, cache, "TTL", "urls:"+path).Int
		if got != "https://fixture.invalid/"+path || ttl < 3598 || ttl > 3599 {
			t.Fatalf("cached URL for %s = %s with TTL %d", path, got, ttl)
		}
	}
	objects.calls = nil
	second, err := profile.Status(t.Context(), call)
	if err != nil || second.SampleCount != 3 || second.URL == nil || *second.URL != *status.URL ||
		slices.ContainsFunc(objects.calls, func(op string) bool { return strings.HasPrefix(op, "sign ") }) {
		t.Fatalf("second status = %+v (%v), calls = %v", second, err, objects.calls)
	}
}

func TestProfileRedisFailureModes(t *testing.T) {
	cache := redistest.Open(t, os.Getenv)
	for _, tc := range []struct {
		name, key string
		profile   bool
		sample    bool
		seed      []string
		wantError bool
	}{
		{name: "no profile ignores stale duration", key: "duration", seed: []string{"SET", "150"}, sample: true},
		{name: "no duration key", profile: true},
		{name: "duration wrong type fails open", key: "duration", seed: []string{"SADD", "12"}, profile: true},
		{name: "duration nonnumeric fails open", key: "duration", seed: []string{"SET", "old"}, profile: true},
		{name: "sample URL wrong type fails closed", key: "sample", seed: []string{"SADD", "broken"}, profile: true, sample: true, wantError: true},
		{name: "profile URL wrong type fails closed", key: "profile", seed: []string{"SADD", "broken"}, profile: true, wantError: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			uid := redistest.Unique(t, "uid-test-speakers-")
			profilePath := uid + "/speech_profile.wav"
			sample := uid + "/additional_profile_recordings/one.wav"
			keys := map[string]string{"duration": "users:" + uid + ":speech_profile_duration", "sample": "urls:" + sample, "profile": "urls:" + profilePath}
			if len(tc.seed) != 0 {
				redisCommand(t, cache, tc.seed[0], keys[tc.key], tc.seed[1])
			}
			objects := &fakeObjects{profile: tc.profile}
			if tc.sample {
				objects.samples = []string{sample}
			}
			got, err := NewProfile(objects, cache).Status(t.Context(), apitest.CallForTest(t, uid))
			if (err != nil) != tc.wantError {
				t.Fatalf("status = %+v, err = %v, want error %v", got, err, tc.wantError)
			}
			if tc.wantError {
				if len(objects.calls) == 0 || slices.ContainsFunc(objects.calls, func(op string) bool { return strings.HasPrefix(op, "sign ") }) {
					t.Fatalf("unexpected signing after cache read failure: %v", objects.calls)
				}
			} else if got.HasProfile != tc.profile || got.DurationSeconds != 0 || got.SampleCount != len(objects.samples) || (got.URL != nil) != tc.profile {
				t.Fatalf("status = %+v, want profile %v, duration 0 and %d samples", got, tc.profile, len(objects.samples))
			}
		})
	}
}

func TestStatusHTTPWithFirestoreGateAndRedis(t *testing.T) {
	cache := redistest.Open(t, os.Getenv)
	bench := openProfileGate(t)
	profilePath := owner + "/speech_profile.wav"
	sample := owner + "/additional_profile_recordings/one.wav"
	durationKey := "users:" + owner + ":speech_profile_duration"
	redisCommand(t, cache, "SADD", durationKey, "bad-duration")
	redisCommand(t, cache, "SET", "urls:"+profilePath, "https://cached.invalid/profile", "EX", "1800")
	objects := &fakeObjects{profile: true, samples: []string{sample}}
	kit := mount(t, bench.store, NewProfile(objects, cache), bench.gate, noopEvent)
	const endpoint = "/v3/speech-profile/status"
	expect(t, request(t, kit, "GET", endpoint, ""), 200, `{"has_profile":true,"duration_seconds":0.0,"sample_count":1,"url":"https://cached.invalid/profile"}`)
	redisCommand(t, cache, "DEL", "urls:"+sample)
	redisCommand(t, cache, "SADD", "urls:"+sample, "unreadable-cache-value")
	resp := request(t, kit, "GET", endpoint, "")
	expect(t, resp, 500, "Internal Server Error")
	if got := resp.Header().Get("Content-Type"); got != "text/plain; charset=utf-8" {
		t.Fatalf("signed-cache error Content-Type = %s", got)
	}
	bench.block()
	resp = request(t, kit, "GET", endpoint, "")
	if resp.Code != 403 {
		t.Fatalf("blocked status = %d %s", resp.Code, resp.Body)
	}
}

func TestProfileObjectErrors(t *testing.T) {
	cache := redistest.Open(t, os.Getenv)
	for _, stage := range []string{"exists", "list", "exists_url", "sign"} {
		t.Run(stage, func(t *testing.T) {
			objects := &fakeObjects{profile: true, failure: stage}
			uid := redistest.Unique(t, "uid-test-speakers-")
			_, err := NewProfile(objects, cache).Status(t.Context(), apitest.CallForTest(t, uid))
			if err == nil {
				t.Fatalf("error at %s did not reach the caller", stage)
			}
		})
	}
}

func TestProfileRejectsForeignSampleBeforeSigning(t *testing.T) {
	cache := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-speakers-")
	objects := &fakeObjects{samples: []string{uid + "-other/additional_profile_recordings/a.wav"}}
	_, err := NewProfile(objects, cache).Status(t.Context(), apitest.CallForTest(t, uid))
	if err == nil || len(objects.calls) != 2 {
		t.Fatalf("expected rejection after existence check and listing, got %v, calls %v", err, objects.calls)
	}
}

func TestSampleURLsSkipForeignPaths(t *testing.T) {
	cache := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-speakers-")
	objects := &fakeObjects{}
	good := uid + "/people_profiles/a/ok.wav"
	paths := []string{"other/people_profiles/a/foreign.wav", good, uid + "/unrelated/sample.wav", uid + "/people_profiles/ab/ok.wav", uid + "/people_profiles/a/../b/ok.wav"}
	profile := NewProfile(objects, cache)
	skipped := 0
	profile.SampleSkipped = func() { skipped++ }
	urls, err := profile.SampleURLs(t.Context(), apitest.CallForTest(t, uid), "a", paths)
	if skipped != len(paths)-1 {
		t.Fatalf("skipped %d of %d samples", skipped, len(paths))
	}
	if err != nil || len(urls) != 1 || !slices.Equal(objects.calls, []string{"sign " + good}) {
		t.Fatalf("unexpected sample access: %v %v", objects.calls, err)
	}
}

func (f *fakeObjects) Delete(_ context.Context, path string) error {
	f.calls = append(f.calls, "delete "+path)
	return nil
}

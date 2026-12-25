package rules

import (
	"errors"
	"testing"
	"time"
)

func TestLocalAudioRetentionExpiresWithoutSnapshotRefresh(t *testing.T) {
	t.Parallel()
	cutoff := time.Date(2027, 1, 8, 0, 0, 0, 0, time.UTC)
	rules := []FlagRule{{Key: "local_audio_retention", Active: true, Rollout: 100, Surfaces: []string{"mobile"}, Platforms: []string{"ios"}, Payload: "{}"}}
	req := ResolveRequest{Surface: SurfaceMobile, Platform: "ios", Now: cutoff.Add(-time.Second)}
	if got := ResolveSurface(rules, req)[0].Resolved; got != (Resolved{Enabled: true, Payload: `{"days":30,"cap_mb":10240}`}) {
		t.Fatalf("before cutoff: %+v", got)
	}
	req.Platform = "android"
	if got := ResolveSurface(rules, req)[0].Resolved; got != (Resolved{}) {
		t.Fatalf("outside platform: %+v", got)
	}
	req.Platform = "ios"
	req.Now = cutoff
	if got := ResolveSurface(rules, req)[0].Resolved; got != (Resolved{}) {
		t.Fatalf("at cutoff: %+v", got)
	}
}

func TestRolloutBucketMatchesPostHogHash(t *testing.T) {
	t.Parallel()
	type vector struct {
		Key    string `json:"key"`
		UID    string `json:"uid"`
		Hex15  string `json:"hex15"`
		Bucket string `json:"bucket"`
	}
	for _, v := range readVectors[[]vector](t, "rollout_hash.json") {
		if got := RolloutBucket(v.Hex15); got != pyFloat(t, v.Bucket) {
			t.Errorf("RolloutBucket(%s) for %q/%q = %v, Python %s", v.Hex15, v.Key, v.UID, got, v.Bucket)
		}
	}
	if got := RolloutBucket("not-hex"); got == got {
		t.Errorf("RolloutBucket of malformed text = %v, want NaN so nobody is enabled below 100%%", got)
	}
}

type resolveVectors struct {
	Docs     map[string]map[string]any `json:"docs"`
	Requests []struct {
		UID      string            `json:"uid"`
		Surface  Surface           `json:"surface"`
		Platform *string           `json:"platform"`
		Build    *string           `json:"build"`
		MinBuild *string           `json:"min_build"`
		Buckets  map[string]string `json:"buckets"`
		Flags    [][4]any          `json:"flags"`
	} `json:"requests"`
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

func TestResolveSurfaceMatchesPythonOnEveryVector(t *testing.T) {
	t.Parallel()
	vectors := readVectors[resolveVectors](t, "resolve.json")
	var rules []FlagRule
	for key, doc := range vectors.Docs {
		rule, err := RuleFromDoc(key, doc)
		if err != nil {
			t.Fatalf("RuleFromDoc(%s): %v", key, err)
		}
		rules = append(rules, rule)
	}
	for i, v := range vectors.Requests {
		buckets := map[string]float64{}
		for key, repr := range v.Buckets {
			buckets[key] = pyFloat(t, repr)
		}
		got := ResolveSurface(rules, ResolveRequest{
			UID: v.UID, Surface: v.Surface, Platform: deref(v.Platform), AppBuild: deref(v.Build),
			HoldIOSMinBuild: deref(v.MinBuild), Buckets: buckets,
		})
		if len(got) != len(v.Flags) {
			t.Errorf("request %d (%s %s): %d flags, Python %d", i, v.UID, v.Surface, len(got), len(v.Flags))
			continue
		}
		for j, flag := range got {
			want := v.Flags[j]
			variant, payload := text(want[2]), text(want[3])
			if flag.Key != want[0] || flag.Enabled != want[1] || flag.Variant != variant || flag.Payload != payload {
				t.Errorf("request %d flag %d = %+v, Python %v", i, j, flag, want)
			}
		}
	}
}

func TestEvaluateRules(t *testing.T) {
	t.Parallel()
	on := FlagRule{Key: "k", Active: true, Rollout: 100, Variant: "v", Payload: "p"}
	cases := []struct {
		name     string
		rule     FlagRule
		platform string
		bucket   float64
		want     bool
	}{
		{"an active rule at 100% enables everyone", on, "", 0.99, true},
		{"an inactive rule enables nobody, even an allowed account", FlagRule{AllowUIDs: []string{"u"}, Rollout: 100}, "", 0, false},
		{"a denied account is disabled at 100%", FlagRule{Active: true, Rollout: 100, DenyUIDs: []string{"u"}}, "", 0, false},
		{"an allowed account is enabled at 0%", FlagRule{Active: true, AllowUIDs: []string{"u"}}, "", 0.5, true},
		{"0% enables nobody else", FlagRule{Active: true}, "", 0, false},
		{"a bucket below the percentage is in", FlagRule{Active: true, Rollout: 50}, "", 0.4999, true},
		{"a bucket at the percentage is out", FlagRule{Active: true, Rollout: 50}, "", 0.5, false},
		{"a platform limit refuses a request with no platform", FlagRule{Active: true, Rollout: 100, Platforms: []string{"ios"}}, "", 0, false},
		{"a platform limit refuses another platform, even an allowed account", FlagRule{Active: true, Rollout: 100, Platforms: []string{"ios"}, AllowUIDs: []string{"u"}}, "android", 0, false},
		{"a platform limit admits its platform", FlagRule{Active: true, Rollout: 100, Platforms: []string{"ios"}}, "ios", 0, true},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := Evaluate(c.rule, "u", c.platform, c.bucket); got.Enabled != c.want {
				t.Fatalf("Evaluate = %+v, want enabled=%v", got, c.want)
			}
		})
	}
	if got := Evaluate(on, "u", "", 0); got.Variant != "v" || got.Payload != "p" {
		t.Fatalf("an enabled flag carries its variant and payload: %+v", got)
	}
	if got := Evaluate(FlagRule{Variant: "v", Payload: "p"}, "u", "", 0); got != (Resolved{}) {
		t.Fatalf("a disabled flag carries neither variant nor payload: %+v", got)
	}
}

func TestRuleFromDocCoercesAsPythonDoes(t *testing.T) {
	t.Parallel()
	rule, err := RuleFromDoc("k", map[string]any{
		"active": true, "rollout_percentage": int64(250), "variant": "", "payload": int64(3),
		"allow_uids": []any{"a", int64(7), 1.5, true, nil}, "deny_uids": "xy", "surfaces": []any{"mobile"},
		"platforms": []any{"ios", "android"},
	})
	if err != nil {
		t.Fatalf("RuleFromDoc: %v", err)
	}
	if !rule.Active || rule.Rollout != 100 || rule.Variant != "" || rule.Payload != "" {
		t.Errorf("scalars: %+v; want active, 100%%, no variant, no payload", rule)
	}
	want := []string{"a", "7", "1.5", "True", "None"}
	for i, uid := range rule.AllowUIDs {
		if uid != want[i] {
			t.Errorf("allow_uids[%d] = %q, want %q (Python str())", i, uid, want[i])
		}
	}
	if len(rule.DenyUIDs) != 2 || rule.DenyUIDs[0] != "x" || rule.DenyUIDs[1] != "y" {
		t.Errorf("a string where a list belongs yields its characters: %v", rule.DenyUIDs)
	}
}

func TestRuleFromDocRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		doc  map[string]any
		want error
	}{
		{"active must be the boolean true, so 1 is inactive", map[string]any{"active": int64(1)}, nil},
		{"a missing platforms field is no limit", map[string]any{}, nil},
		{"platforms that is not a list is invalid", map[string]any{"platforms": "ios"}, ErrInvalidPlatforms},
		{"a null platforms field is invalid", map[string]any{"platforms": nil}, ErrInvalidPlatforms},
		{"an unknown platform is invalid", map[string]any{"platforms": []any{"ios", "web"}}, ErrInvalidPlatforms},
		{"a percentage that is not a number fails the refresh", map[string]any{"rollout_percentage": "half"}, ErrUnreadableRule},
		{"a numeric string percentage is read", map[string]any{"rollout_percentage": "25"}, nil},
		{"a truthy number where a list belongs fails the refresh", map[string]any{"surfaces": int64(3)}, ErrUnreadableRule},
		{"a zero where a list belongs is empty", map[string]any{"surfaces": int64(0), "allow_uids": false}, nil},
		{"a container inside a list fails the refresh", map[string]any{"allow_uids": []any{map[string]any{"a": int64(1)}}}, ErrUnreadableRule},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			rule, err := RuleFromDoc("k", c.doc)
			if !errors.Is(err, c.want) {
				t.Fatalf("RuleFromDoc error = %v, want %v", err, c.want)
			}
			if err == nil && rule.Active {
				t.Fatalf("rule is active: %+v", rule)
			}
		})
	}
	for value, want := range map[any]float64{-5.0: 0, 0.5: 0.5, 100.5: 100, true: 1, nil: 0} {
		rule, err := RuleFromDoc("k", map[string]any{"rollout_percentage": value})
		if err != nil || rule.Rollout != want {
			t.Errorf("rollout_percentage %v = %v (%v), want %v", value, rule.Rollout, err, want)
		}
	}
}

func TestDisabledRuleKeepsOnlyItsSurfaces(t *testing.T) {
	t.Parallel()
	doc := map[string]any{"active": true, "rollout_percentage": int64(100), "platforms": "ios", "surfaces": []any{"mobile"}}
	if _, err := RuleFromDoc("k", doc); !errors.Is(err, ErrInvalidPlatforms) {
		t.Fatalf("RuleFromDoc error = %v, want ErrInvalidPlatforms", err)
	}
	rule, err := DisabledRule("k", doc)
	if err != nil || rule.Active || rule.Rollout != 0 || len(rule.Surfaces) != 1 || rule.Surfaces[0] != "mobile" {
		t.Fatalf("DisabledRule = %+v, %v; want inactive on mobile", rule, err)
	}
	flags := ResolveSurface([]FlagRule{rule}, ResolveRequest{UID: "u", Surface: SurfaceMobile})
	if len(flags) != 1 || flags[0].Enabled {
		t.Fatalf("flags = %+v; want the key listed as disabled", flags)
	}
}

func TestBuildAtLeastRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name           string
		build, minimum string
		want           bool
	}{
		{"a build at the minimum is admitted", "100", "100", true},
		{"a build below the minimum is refused", "99", "100", false},
		{"leading zeros do not change a build number", "0100", "100", true},
		{"a number longer than 64 bits is compared, not overflowed", "100000000000000000000000000001", "100000000000000000000000000000", true},
		{"no minimum configured admits nobody", "100", "", false},
		{"a zero minimum admits nobody", "100", "0", false},
		{"a build that is not decimal digits is refused", "1.2", "1", false},
		{"no build header is refused", "", "1", false},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := BuildAtLeast(c.build, c.minimum); got != c.want {
				t.Fatalf("BuildAtLeast(%q, %q) = %v, want %v", c.build, c.minimum, got, c.want)
			}
		})
	}
}

func TestServeSnapshotRules(t *testing.T) {
	t.Parallel()
	const bound = 10 * time.Minute
	cases := []struct {
		name               string
		configured, loaded bool
		age                time.Duration
		want               SnapshotState
	}{
		{"no store configured", false, false, 0, SnapshotUnconfigured},
		{"nothing read yet is unreadable", true, false, 0, SnapshotUnreadable},
		{"a snapshot the store confirmed within the bound is served", true, true, bound, SnapshotLive},
		{"a snapshot older than the bound is refused", true, true, bound + time.Second, SnapshotStale},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := ServeSnapshot(c.configured, c.loaded, c.age, bound); got != c.want {
				t.Fatalf("ServeSnapshot = %v, want %v", got, c.want)
			}
		})
	}
	if len(SnapshotStates()) != 4 || len(Surfaces()) != 4 {
		t.Fatalf("closed sets changed: %v %v", SnapshotStates(), Surfaces())
	}
}

func TestRefreshCadenceRules(t *testing.T) {
	t.Parallel()
	never := 24 * time.Hour
	cases := []struct {
		name string
		got  bool
		want bool
	}{
		{"nothing is due inside both cadences", RefreshDue(14*time.Second, 59*time.Second), false},
		{"the Redis check is due after 15 s", RefreshDue(15*time.Second, 0), true},
		{"the store poll is due after 60 s", RefreshDue(0, 60*time.Second), true},
		{"a cold process is due", RefreshDue(never, never), true},
		{"Redis is asked only when its cadence has elapsed", RedisCheckDue(14 * time.Second), false},
		{"Redis is asked after 15 s", RedisCheckDue(15 * time.Second), true},
		{"the store is read when the poll is due", StoreReadDue(60*time.Second, false, 0, true, 3), true},
		{"the store is read when the hint differs from the held version", StoreReadDue(0, true, 4, true, 3), true},
		{"the store is read when a hint arrives and nothing is held", StoreReadDue(0, true, 3, false, 0), true},
		{"the store is not read when the hint equals the held version", StoreReadDue(0, true, 3, true, 3), false},
		{"no hint and no poll due reads nothing", StoreReadDue(59*time.Second, false, 0, true, 3), false},
	}
	for _, c := range cases {
		if c.got != c.want {
			t.Errorf("%s: got %v, want %v", c.name, c.got, c.want)
		}
	}
}

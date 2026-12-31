package edge

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ArmStore returns the winner, including a concurrent claim. Only acknowledged arms may be served.
type ArmStore interface {
	Resolve(context.Context, apix.Call, string, map[string]any, Eligibility, *Exposure) (string, error)
}

// Exposure tracks valid arms and stops further sends after a refusal in this request.
type Exposure struct {
	Arms    []string
	Refused bool
}

// Eligibility asks for pendant evidence only when the rule needs it.
type Eligibility func(map[string]any, HistoryReader) bool

// HistoryReader loads only the evidence needed for the pending claim.
type HistoryReader func(needProof, needFirst bool) PendantHistory

// PendantHistory reports the latest recording, earliest proven connection and ownership evidence.
type PendantHistory struct {
	Last, First time.Time
	Proven      bool
}

type experiment struct {
	Arms      json.RawMessage   `json:"arms"`
	Payloads  map[string]any    `json:"payloads"`
	Overrides map[string]string `json:"overrides"`
	Audience  audience          `json:"audience"`
	Start     *time.Time        `json:"start"`
	names     []string
	weights   []float64
	total     float64
}

type audience struct {
	Builds  map[string]int64     `json:"min_build"`
	Plans   []string             `json:"plans"`
	Wore    *int64               `json:"wore_within_days"`
	First   *int64               `json:"first_connection_within_days"`
	Owner   bool                 `json:"owner"`
	Outside map[string]time.Time `json:"outside_paywall_tests"`
}

func (e *experiment) loadArms() bool {
	if len(e.Arms) == 0 || string(e.Arms) == "null" {
		e.Arms = json.RawMessage(`{"control":1,"test":1}`)
	}
	d := json.NewDecoder(strings.NewReader(string(e.Arms)))
	if token, err := d.Token(); err != nil || token != json.Delim('{') {
		return false
	}
	for d.More() {
		token, err := d.Token()
		name, ok := token.(string)
		var w float64
		if err != nil || !ok || name == "" || strings.TrimSpace(name) != name || d.Decode(&w) != nil || w <= 0 {
			return false
		}
		e.total += w
		e.names = append(e.names, name)
		e.weights = append(e.weights, e.total)
	}
	return len(e.names) >= 2
}

func (e *experiment) parse(payload string) bool {
	var raw struct {
		Experiment json.RawMessage `json:"experiment"`
	}
	if json.Unmarshal([]byte(payload), &raw) != nil || string(raw.Experiment) == "null" {
		return false
	}
	d := json.NewDecoder(strings.NewReader(string(raw.Experiment)))
	d.DisallowUnknownFields()
	if d.Decode(e) != nil || !e.loadArms() {
		return false
	}
	for k := range e.Payloads {
		if !slices.Contains(e.names, k) {
			return false
		}
	}
	for _, arm := range e.Overrides {
		if !slices.Contains(e.names, arm) {
			return false
		}
	}
	return e.Audience.valid()
}

func (a audience) valid() bool {
	if a.Wore != nil && *a.Wore < 1 || a.First != nil && *a.First < 1 {
		return false
	}
	for k, n := range a.Builds {
		if (k != "ios" && k != "android") || n < 1 {
			return false
		}
	}
	for _, p := range a.Plans {
		if !slices.Contains([]string{"free", "trial", "paying"}, p) {
			return false
		}
	}
	for k := range a.Outside {
		if !slices.Contains([]string{"trial_terms", "placement", "hard_position"}, k) {
			return false
		}
	}
	return true
}

func accountMap(raw any) map[string]any {
	if v, ok := raw.(map[string]any); ok {
		return v
	}
	return nil
}

func (a audience) admits(u map[string]any, now time.Time, history HistoryReader) bool {
	sub := accountMap(u["subscription"])
	plan := "free"
	if id, ok := sub["plan"].(string); ok && slices.Contains([]string{"plus", "unlimited", "unlimited_v2", "architect", "operator"}, id) {
		plan = "paying"
		if trialLive(sub["trial_end"], now) {
			plan = "trial"
		}
	}
	if len(a.Plans) > 0 && !slices.Contains(a.Plans, plan) {
		return false
	}
	tests := accountMap(u["paywall_tests"])
	onboarding := accountMap(u["onboarding"])
	done := onboarding["completed"] == true || onboarding["device_onboarding_completed"] == true
	for k, until := range a.Outside {
		if now.Before(until) && (!done || tests[k] != nil) {
			return false
		}
	}
	return a.pendant(u, now, history)
}

func trialLive(raw any, now time.Time) bool {
	switch end := raw.(type) {
	case int64:
		return end > now.Unix()
	case float64:
		return end > float64(now.Unix())+float64(now.Nanosecond())/1e9
	}
	return false
}

func earlier(a, b time.Time) time.Time {
	if a.IsZero() || !b.IsZero() && b.Before(a) {
		return b
	}
	return a
}

func within(stamp, now time.Time, days *int64) bool {
	return days == nil || !stamp.IsZero() && !stamp.Before(now.AddDate(0, 0, -int(min(*days, 3652059))))
}

func (a audience) pendant(u map[string]any, now time.Time, history HistoryReader) bool {
	if !a.Owner && a.Wore == nil && a.First == nil {
		return true
	}
	var paired time.Time
	if t, ok := u["first_device_paired_at"].(time.Time); ok {
		paired = t
	}
	for _, v := range accountMap(u["paired_pendants"]) {
		if stamp, ok := accountMap(v)["first_paired_at"].(time.Time); ok {
			paired = earlier(paired, stamp)
		}
	}
	if !paired.IsZero() && a.Wore == nil && a.First == nil {
		return true
	}
	h := history(paired.IsZero(), a.First != nil)
	if paired.IsZero() && (!h.Proven || h.Last.IsZero()) {
		return false
	}
	return within(h.Last, now, a.Wore) && within(earlier(paired, h.First), now, a.First)
}

func (e *experiment) draw(key, uid string) string {
	h := sha256.Sum256([]byte(key + ":" + uid))
	bucket := float64(binary.BigEndian.Uint32(h[:4]) % 10000)
	bound := 0.0
	for i, w := range e.weights {
		bound = max(bound+1, math.RoundToEven(w/e.total*10000))
		if bucket < bound {
			return e.names[i]
		}
	}
	return e.names[len(e.names)-1]
}

type experiments struct {
	flags FlagStore
	store ArmStore
	clk   clock.Clock
}
type assignment struct {
	Key     string  `json:"key"`
	Arm     string  `json:"arm"`
	Payload *string `json:"payload_json"`
}

func experimentKeys(body []byte) ([]string, *apix.Error) {
	var raw any
	if len(body) > 0 && json.Unmarshal(body, &raw) != nil {
		return nil, apix.BadJSON(0)
	}
	fields, ok := raw.(map[string]any)
	issue := apix.Issue{Type: "missing", Msg: "Field required", Loc: []any{"body"}, Input: raw}
	if !ok {
		if raw != nil {
			issue.Type = "model_attributes_type"
			issue.Msg = "Input should be a valid dictionary or object to extract fields from"
		}
		return nil, apix.Invalid(issue)
	}
	issue.Loc = append(issue.Loc, "keys")
	v, exists := fields["keys"]
	if !exists {
		return nil, apix.Invalid(issue)
	}
	issue.Input = v
	list, ok := v.([]any)
	if !ok {
		issue.Type = "list_type"
		issue.Msg = "Input should be a valid list"
		return nil, apix.Invalid(issue)
	}
	if len(list) > 20 {
		issue.Type = "too_long"
		issue.Msg = "List should have at most 20 items after validation, not " + strconv.Itoa(len(list))
		issue.Context = map[string]any{"field_type": "List", "max_length": 20, "actual_length": len(list)}
		return nil, apix.Invalid(issue)
	}
	var keys []string
	var issues []apix.Issue
	for i, item := range list {
		key, valid := item.(string)
		if !valid {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", "keys", i}, Msg: "Input should be a valid string", Input: item})
		} else if !slices.Contains(keys, key) {
			keys = append(keys, key)
		}
	}
	if len(issues) > 0 {
		return nil, apix.Invalid(issues...)
	}
	return keys, nil
}

func singleValue(in apix.Input, name string) *string {
	if v := in.HeaderValues(name); len(v) == 1 {
		return &v[0]
	}
	return nil
}

func (e *experiment) eligible(r rules.FlagRule, uid, platform string, build *int64, now time.Time) Eligibility {
	return func(u map[string]any, history HistoryReader) bool {
		minimum, ok := e.Audience.Builds[platform]
		if len(e.Audience.Builds) > 0 && (!ok || build == nil || *build < minimum) {
			return false
		}
		if e.Start != nil && now.Before(*e.Start) {
			return false
		}
		if slices.Contains(r.AllowUIDs, uid) {
			return true
		}
		return rolloutHash.Available() && rules.Evaluate(r, uid, platform, rolloutBucket(r.Key, uid)).Enabled && e.Audience.admits(u, now, history)
	}
}

func (e *experiment) resolve(ctx context.Context, c apix.Call, x experiments, exposure *Exposure, r rules.FlagRule, in apix.Input, now time.Time) (assignment, bool) {
	uid := c.Tenant()
	platform := ""
	header := singleValue(in, "X-App-Platform")
	if header != nil {
		platform = *header
	}
	if len(r.Platforms) > 0 && !slices.Contains(r.Platforms, platform) {
		return assignment{}, false
	}
	arm, forced := e.Overrides[uid]
	if !forced {
		var build *int64
		if b := singleValue(in, "X-App-Build"); b != nil && len(*b) > 0 && len(*b) <= 12 && strings.Trim(*b, "0123456789") == "" {
			if n, err := strconv.ParseInt(*b, 10, 64); err == nil {
				build = &n
			}
		}
		proposal := map[string]any{"arm": e.draw(r.Key, uid), "platform": header, "build": build, "assigned_at": now}
		var err error
		exposure.Arms = e.names
		arm, err = x.store.Resolve(ctx, c, r.Key, proposal, e.eligible(r, uid, platform, build, now), exposure)
		if err != nil || !slices.Contains(e.names, arm) {
			return assignment{}, false
		}
	}
	a := assignment{Key: r.Key, Arm: arm}
	if v, ok := e.Payloads[arm]; ok {
		payload, err := json.Marshal(v)
		if err != nil {
			return assignment{}, false
		}
		a.Payload = new(string(payload))
	}
	return a, forced
}

func (x experiments) serve(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	keys, bad := experimentKeys(in.Body)
	if bad != nil {
		return apix.Output{}, bad
	}
	now := x.clk.Now().UTC()
	snapshot := x.flags.Snapshot(ctx, c)
	forced, stored := []assignment{}, []assignment{}
	var exposure Exposure
	for _, key := range keys {
		for _, r := range snapshot.Rules {
			var e experiment
			if key != r.Key || !r.Active || slices.Contains(r.DenyUIDs, c.Tenant()) || !e.parse(r.Payload) {
				continue
			}
			a, override := e.resolve(ctx, c, x, &exposure, r, in, now)
			if override {
				forced = append(forced, a)
			} else if a.Arm != "" {
				stored = append(stored, a)
			}
		}
	}
	return apix.Output{Body: map[string]any{"assignments": append(forced, stored...)}}, nil
}

// ExperimentUnit requires full wiring independently of read-only edge routes.
func ExperimentUnit(flags FlagStore, store ArmStore, clk clock.Clock) apix.Unit {
	p := user(apix.DomainUserProfile, false, apix.NoRateLimit())
	p.AuthActivity, p.Effect, p.MaxBodyBytes = apix.AuthWithActivityHooks, apix.EffectMutation, 1<<20
	p.Headers = []string{"X-App-Platform", "X-App-Build"}
	return apix.Unit{Name: "flag-experiments", Reasons: []apix.Reason{ReasonFlagsUnreadable}, Routes: []apix.Route{{Method: "POST", Pattern: "/v1/experiments/assignments", Policy: p, Handle: experiments{flags, store, clk}.serve}}}
}

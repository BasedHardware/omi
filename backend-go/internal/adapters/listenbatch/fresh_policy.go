package listenbatch

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

// FreshPolicy is separate from reconnect eligibility. Existing batch ownership
// survives a rollback of the independent mobile and pipeline rollout controls.
type FreshPolicy struct {
	Stage, V3Stage              string
	MobilePercent, BatchPercent float64
	Holdout                     bool
	FirstWeek                   time.Duration
	// SealPercent is the share of owners whose new recordings Go seals.
	SealPercent float64
}

// SealSalt is config.record_seal_owner.COHORT_SALT. Renaming it reassigns every owner.
const SealSalt = "go_record_seal_owner_v1"

func (f *FreshPolicy) goSeals(uid string) bool {
	return uid != "" && listen.Bucket(uid, SealSalt) < f.SealPercent
}

type initial struct {
	svc        *Service
	appVersion string
	recording  bool
}

func (p *Producer) fresh() *initial {
	if p.binding.proof == nil {
		return nil
	}
	return p.binding.proof.fresh
}

// config.server_batch.selected and config.policy.batch.resolve_batch_policy
// use the same unsalted cohort, distinct from the listend and raw-live salts.
func mobileBucket(uid string) float64 {
	sum := sha256.Sum256([]byte(uid))
	return float64(binary.BigEndian.Uint32(sum[:4])) / (1 << 32) * 100
}

func optional(tx *docstore.Tx, collection, id string) (row, error) {
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		return nil, err
	}
	var doc row
	exists, err := tx.Get(ref, &doc)
	if err != nil || !exists {
		return nil, err
	}
	if doc == nil {
		return nil, listen.ErrBatchFenced
	}
	return doc, nil
}

func membership(tx *docstore.Tx, uid, stage string) (row, error) {
	data, err := optional(tx, "rollout_cohorts", uid)
	if err != nil || data == nil {
		return nil, err
	}
	all, ok := data["cohorts"].(row)
	if !ok {
		return nil, listen.ErrBatchFenced
	}
	for _, entry := range all {
		flags, valid := entry.(row)
		if !valid {
			return nil, listen.ErrBatchFenced
		}
		for _, flag := range flags {
			if _, boolean := flag.(bool); !boolean {
				return nil, listen.ErrBatchFenced
			}
		}
	}
	return get[row](all, stage), nil
}

func (f *FreshPolicy) batchPercent(tx *docstore.Tx) (float64, error) {
	ramp, err := optional(tx, "rollout_cohorts", "_ramp")
	if err != nil || ramp == nil {
		return f.BatchPercent, err
	}
	rev, ok := ramp["revision"].(int64)
	envs, valid := ramp["envs"].(row)
	if !ok || rev < 0 || !valid || ramp["schema_version"] != int64(1) {
		return 0, listen.ErrBatchFenced
	}
	raw, exists := envs[f.Stage]
	if !exists {
		return f.BatchPercent, nil
	}
	env, ok := raw.(row)
	if !ok {
		return 0, listen.ErrBatchFenced
	}
	if _, exists = env["percents"]; !exists {
		return f.BatchPercent, nil
	}
	percents, ok := env["percents"].(row)
	if !ok {
		return 0, listen.ErrBatchFenced
	}
	value, present := percents["batch-pipeline"]
	if !present {
		return f.BatchPercent, nil
	}
	percent := number(value)
	if !(percent >= 0 && percent <= 100) {
		return 0, listen.ErrBatchFenced
	}
	return percent, nil
}

func number(raw any) float64 {
	switch v := raw.(type) {
	case int64:
		return float64(v)
	case float64:
		return v
	default:
		return -1
	}
}

func (f *FreshPolicy) resolve(tx *docstore.Tx, uid string, capable bool) (bool, error) {
	bucket := mobileBucket(uid)
	if strings.HasPrefix(uid, "_ramp") || bucket >= f.MobilePercent {
		return false, listen.ErrBatchFenced
	}
	members, err := membership(tx, uid, f.Stage)
	if err != nil {
		return false, err
	}
	pct, err := f.batchPercent(tx)
	if err != nil {
		return false, err
	}
	if bucket >= pct && members["batch-pipeline"] != true {
		return false, listen.ErrBatchFenced
	}
	// utils.conversations.v3.triggers.mark_new. The stored marker controls
	// downstream processing even if a cohort changes after the create.
	v3 := f.V3Stage != "off" && (capable || members["conversations-v3"] == true)
	return v3 && (!f.Holdout || members["conversations-v3-holdout"] != true), nil
}

func (f *FreshPolicy) capable(ctx context.Context, redis *redisx.Client, uid string) (bool, error) {
	if f.V3Stage == "off" {
		return false, nil
	}
	_, yes, err := redis.Get(ctx, "conversations_v3:client_capable:"+uid)
	if err != nil || !yes || f.V3Stage == "all" {
		return yes, err
	}
	_, seen, err := redis.Get(ctx, "episodes:client_seen:"+uid)
	return seen, err
}

var firstRunBuild = regexp.MustCompile(`^0*1\.0+\.0*60([3-6])(?:[^0-9]|$)`)

func freshProfile(user row, platform, version string) bool {
	if !englishOnly(user["live_stt_language_sessions_v2"]) {
		return false
	}
	if v, exists := user["byok"]; exists {
		byok, ok := v.(row)
		if !ok || !clearFields(byok, "active") {
			return false
		}
	}
	// Plus's remaining-minute warning is owned by the Python bootstrap.
	if get[row](user, "subscription")["plan"] == "plus" {
		return false
	}
	build := firstRunBuild.FindStringSubmatch(strings.TrimSpace(version))
	if len(build) > 0 && (platform == "android" || build[1] != "6") {
		onboard := get[row](user, "onboarding")
		return onboard["completed"] == true || onboard["device_onboarding_completed"] == true
	}
	return true
}

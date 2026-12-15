package syncintake

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	batchrules "github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type row = map[string]any

type authority struct {
	epoch, generation int64
	language          string
}

func read(tx *docstore.Tx, collection, id string, more ...string) (row, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, err
	}
	var data row
	exists, err := tx.Get(ref, &data)
	if err != nil || !exists {
		return nil, err
	}
	return data, nil
}

func number(v any) float64 {
	switch n := v.(type) {
	case int64:
		return float64(n)
	case float64:
		return n
	default:
		return math.NaN()
	}
}

func field[T any](m row, key string) T {
	if v, ok := m[key].(T); ok {
		return v
	}
	var empty T
	return empty
}

func inCohort(ramp row, uid, stage string) bool {
	const salt = "go-batch-bucket-percent"
	envs := field[row](ramp, "envs")
	env := field[row](envs, stage)
	percents := field[row](env, "percents")
	percent := number(percents[salt])
	sum := sha256.Sum256([]byte(salt + ":" + uid))
	return percent > 0 && percent <= 100 && float64(binary.BigEndian.Uint32(sum[:4]))/4294967296*100 < percent
}

func denied(m row, flags ...string) bool {
	for _, key := range flags {
		if v, ok := m[key]; ok && v != false {
			return true
		}
	}
	return false
}

// authorize re-reads the same owner and control documents as the Python
// edge. A missing pin is never an invitation to enroll or transfer custody.
func (s *Store) authorize(ctx context.Context, c docstore.Live, b api.Batch, policy *api.Admission) (authority, error) {
	uid := c.Tenant()
	var auth authority
	if strings.HasPrefix(uid, "_ramp") || len(uid) > 256 || strings.TrimSpace(uid) != uid || uid == "" || strings.Contains(uid, "/") {
		return auth, api.ErrUnavailable
	}
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var err error
		auth, err = s.pin(tx, uid, hash)
		if err != nil {
			return err
		}
		ledger := "sync_content_ledger"
		if s.Stage != "prod" {
			ledger += "_" + s.Stage
		}
		prior, err := read(tx, "users", uid, ledger, b.ContentID)
		if err != nil || prior != nil {
			return api.ErrUnavailable
		}
		user, err := read(tx, "users", uid)
		if err != nil || user == nil {
			return api.ErrUnavailable
		}
		auth.language, err = languageFor(tx, user, uid, b.Conversation)
		if err != nil {
			return err
		}
		if policy != nil {
			return s.checkLimits(tx, uid, b, user, policy)
		}
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return authority{}, api.ErrPrivacyBlocked
	}
	if err != nil && !errors.Is(err, api.ErrPrivacyBlocked) {
		return authority{}, api.ErrUnavailable
	}
	return auth, err
}

func (s *Store) checkLimits(tx *docstore.Tx, uid string, b api.Batch, user row, p *api.Admission) error {
	sub, err := rules.ParseSubscription(user, false)
	if err != nil {
		return api.ErrUnavailable
	}
	plan, err := sub.ValidPlan(b.Received, nil)
	if err != nil {
		return api.ErrUnavailable
	}
	// The session store reserves the actual seconds under its tenant lock.
	// Keep phone-only accounts outside this route until a grant is present.
	if (plan == "" || plan == rules.Basic) && user["new_free_transcription_grant"] != true {
		return api.ErrUnavailable
	}
	if b.Lane == "fresh" && s.FairUse {
		state, e := read(tx, "users", uid, "fair_use_state", "current")
		if e != nil {
			return api.ErrUnavailable
		}
		if state["stage"] == "restrict" {
			return api.ErrUnavailable
		}
	}
	if b.Lane == "backfill" && plan == "unlimited_v2" && s.BackfillLimit > 0 {
		return s.checkDay(tx, uid, b, p)
	}
	return nil
}

// Preflight refuses a missing authority or unsupported route before writing bytes.
func (s *Store) Preflight(ctx context.Context, c apix.Call, b api.Batch) (api.Admission, error) {
	p := api.Admission{Standby: s.Standby, BackfillPaused: s.BackfillPaused}
	if p.Standby || p.BackfillPaused && b.Lane == "backfill" {
		return p, nil
	}
	_, err := s.authorize(ctx, c, b, &p)
	if err == nil && s.FairUse && b.Lane == "fresh" && s.DailyLimit > 0 {
		p.Restricted, err = s.OverLimit(ctx, c, b.Received, s.DailyLimit)
		if err != nil {
			return p, api.ErrUnavailable
		}
	}
	return p, err
}

func (s *Store) pin(tx *docstore.Tx, uid, hash string) (authority, error) {
	ramp, err := read(tx, "rollout_cohorts", "_ramp")
	if err != nil || !inCohort(ramp, uid, s.Stage) {
		return authority{}, api.ErrUnavailable
	}
	owner, err := read(tx, "batch_pipeline_"+s.Stage+"_owners", hash)
	if err != nil || owner["go_batch_external"] != true || (owner["batch_engine"] != "go" && owner["batch_engine"] != "to_go") {
		return authority{}, api.ErrUnavailable
	}
	epoch, ok := owner["batch_engine_epoch"].(int64)
	if !ok || epoch <= 0 {
		return authority{}, api.ErrUnavailable
	}
	privacy, err := read(tx, "batch_pipeline_privacy", hash)
	if err != nil || privacy["go_batch_custody"] != true {
		return authority{}, api.ErrUnavailable
	}
	if denied(privacy, "blocked", "purging", "go_user_refused", "go_deleting", "go_deletion_refused") {
		return authority{}, api.ErrPrivacyBlocked
	}
	generation, ok := privacy["generation"].(int64)
	if !ok && privacy["generation"] != nil || generation < 0 {
		return authority{}, api.ErrUnavailable
	}

	return authority{epoch: epoch, generation: generation}, nil
}

func languageFor(tx *docstore.Tx, user row, uid, conversation string) (string, error) {
	if user["migration_status"] != nil || user["private_cloud_sync_enabled"] != true ||
		(user["data_protection_level"] != "enhanced" && user["data_protection_level"] != "standard") {
		return "", api.ErrPrivacyBlocked
	}
	if keys, exists := user["byok"]; exists {
		byok, valid := keys.(row)
		if !valid || denied(byok, "active") {
			return "", api.ErrUnavailable
		}
	}
	language := field[string](user, "language")
	if conversation != "" {
		target, e := read(tx, "users", uid, "conversations", conversation)
		if e != nil || target == nil {
			return "", api.ErrUnavailable
		}
		if denied(target, "deleted", "discarded", "is_deleted", "uses_custom_stt") || target["deleted_at"] != nil {
			return "", api.ErrPrivacyBlocked
		}
		if target["record_lane_owner"] != nil || target["merged_into"] != nil || target["redirect_to"] != nil {
			return "", api.ErrUnavailable
		}
		if l := field[string](target, "language"); l != "" {
			language = l
		}
	}
	return gpuLanguage(language)
}

func gpuLanguage(language string) (string, error) {
	if language == "" {
		language = "multi"
	}

	// Provider-only languages need vendor speech spans before admission.
	// Leave them on the device until that policy can be satisfied here.
	gpu := batchrules.VendorRouteTable{Rows: []batchrules.VendorRouteRow{
		{LanguageClass: "*", Options: []batchrules.VendorRouteOption{{Route: batchrules.RouteGPU}}},
	}}
	if len(batchrules.CapableVendorRoutes(gpu, language)) == 0 {
		return "", api.ErrUnavailable
	}
	return language, nil
}

func (s *Store) checkDay(tx *docstore.Tx, uid string, b api.Batch, p *api.Admission) error {
	day := b.Received.UTC().Truncate(24 * time.Hour)
	var total float64
	for i := range 24 {
		usage, e := read(tx, "users", uid, "hourly_usage", day.Add(time.Duration(i)*time.Hour).Format("2006-01-02-15"))
		if e != nil {
			return api.ErrUnavailable
		}
		if n := number(usage["transcription_seconds"]); n > 0 {
			total += math.Trunc(n)
		}
	}
	p.DailyCap = total >= s.BackfillLimit.Seconds()
	return nil
}

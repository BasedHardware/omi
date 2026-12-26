package syncintake

import (
	"context"
	"crypto/sha256"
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
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type row = map[string]any

type authority struct {
	uploadRamp        row
	epoch, generation int64
	handback          bool
	language, target  string
	restrictUntil     time.Time
	unlimited         bool
	// plan is read from the same users snapshot; planOK is false when it is malformed.
	plan   session.PlanObservation
	planOK bool
}

func observePlan(user row, now time.Time) (session.PlanObservation, bool) {
	plan, err := rules.ObserveAccountPlan(user, now)
	return session.PlanObservation{Plan: plan.ID, PaidUntil: plan.PaidUntil, NewFree: plan.NewFree, Now: now}, err == nil
}

// same compares the custody fields. Policy and plan facts are not custody.
func (a authority) same(b authority) bool {
	return a.epoch == b.epoch && a.generation == b.generation && a.handback == b.handback &&
		a.language == b.language && a.target == b.target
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

func denied(m row, flags ...string) bool {
	for _, key := range flags {
		if v, ok := m[key]; ok && v != false {
			return true
		}
	}
	return false
}

// authorize re-reads the same owner and control documents as the Python
// edge. Epoch zero is a candidate only. It cannot stage or issue receipts.
func (s *Store) authorize(ctx context.Context, c docstore.Live, b api.Batch, policy *api.Admission, ramp row) (authority, error) {
	uid := c.Tenant()
	var auth authority
	if s.Stage != "prod" || uid == s.ProtectedUID || strings.HasPrefix(uid, "_ramp") || len(uid) > 256 || strings.TrimSpace(uid) != uid || uid == "" || strings.Contains(uid, "/") {
		return auth, api.ErrUnavailable
	}
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var err error
		auth, err = s.pin(tx, uid, hash, ramp)
		if err != nil || auth.handback {
			return err
		}
		prior, err := read(tx, "users", uid, "sync_content_ledger", b.ContentID)
		if err != nil || prior != nil {
			return api.ErrUnavailable
		}
		user, err := read(tx, "users", uid)
		if err != nil || user == nil {
			return api.ErrUnavailable
		}
		auth.language, auth.target, err = targetPolicy(tx, user, uid, b.Conversation)
		if err != nil {
			return err
		}
		auth.plan, auth.planOK = observePlan(user, s.Clock.Now().UTC())
		if policy != nil {
			return s.checkLimits(tx, uid, b, user, policy, &auth)
		}
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return authority{}, api.ErrPrivacyBlocked
	}
	if err != nil && !errors.Is(err, api.ErrPrivacyBlocked) {
		return authority{}, api.ErrUnavailable
	}
	if auth.handback && policy == nil {
		return authority{}, api.ErrUnavailable
	}
	return auth, err
}

func (s *Store) checkLimits(tx *docstore.Tx, uid string, b api.Batch, user row, p *api.Admission, auth *authority) error {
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
	if b.Lane == "fresh" && s.FairUse && !s.Exempt[uid] {
		state, e := read(tx, "users", uid, "fair_use_state", "current")
		if e != nil {
			return api.ErrUnavailable
		}
		auth.restrictUntil = restriction(state)
		switch sub.Plan {
		case "unlimited", "unlimited_v2", "architect", "operator":
			auth.unlimited = true
		}
	}
	if b.Lane == "backfill" && plan == "unlimited_v2" && s.BackfillLimit > 0 {
		if s.OrdinaryOnly {
			return api.ErrUnavailable
		}
		return s.checkDay(tx, uid, b, p)
	}
	return nil
}

// Preflight answers only the configured pauses. Submit reads authority and
// policy once, under the barriers it holds until admission, before any byte
// is staged, so an earlier read can never stand in for that check.
func (s *Store) Preflight(context.Context, apix.Call, api.Batch) (api.Admission, error) {
	return api.Admission{Standby: s.Standby, BackfillPaused: s.BackfillPaused}, nil
}

// admit is the pre-staging fence: the owner, privacy, account, target and
// policy walk under Submit's SQL privacy, tenant erasure and content barriers.
// A handback owner is returned as handback, for Submit to resume after it
// releases them.
func (s *Store) admit(ctx context.Context, a queue.Admitting, b api.Batch) (authority, error) {
	p := api.Admission{Standby: s.Standby, BackfillPaused: s.BackfillPaused}
	auth, err := s.authorize(ctx, a, b, &p, nil)
	if err == nil && auth.handback {
		return authority{}, handback{epoch: auth.epoch}
	}
	if err == nil && s.FairUse && b.Lane == "fresh" && !s.Exempt[a.Tenant()] {
		err = s.checkSpeech(ctx, a, b.Received, auth, &p)
	}
	if err == nil && p.Refuses(b) {
		err = &api.RefusedError{Admission: p}
	}
	return auth, err
}

// handback names an owner whose engine is returning to Python. Submit runs
// the handback write outside its barriers and never accepts the WAL.
type handback struct{ epoch int64 }

func (handback) Error() string { return "owner handback" }

// resume advances a handback once Submit has released its barriers. Even
// the final page never accepts this WAL.
func (s *Store) resume(ctx context.Context, c apix.Call, h handback) error {
	_, err := s.Handback(ctx, c, h.epoch)
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, queue.ErrErased) {
		return api.ErrPrivacyBlocked
	}
	return api.ErrUnavailable
}

func externalEpoch(owner row) (int64, bool) {
	epoch, ok := owner["batch_engine_epoch"].(int64)
	return epoch, owner["go_batch_external"] == true && ok && epoch > 0 && epoch < math.MaxInt64
}

func stageRamp(tx *docstore.Tx, snapshot row) (row, error) {
	if snapshot != nil {
		return snapshot, nil
	}
	return read(tx, "rollout_cohorts", "_ramp")
}

func (s *Store) pin(tx *docstore.Tx, uid, hash string, ramp row) (authority, error) {
	owner, err := read(tx, "batch_pipeline_prod_owners", hash)
	if err != nil {
		return authority{}, err
	}
	epoch, external := externalEpoch(owner)
	engine, pinned := owner["batch_engine"]
	established := engine == "go" && external
	if s.OrdinaryOnly && !established {
		return authority{}, api.ErrUnavailable
	}
	if engine == "to_python" && external {
		return authority{epoch: epoch, handback: true}, nil
	}
	ramp, err = s.checkIntake(tx, uid, ramp, external && (engine == "go" || engine == "to_go"))
	if err != nil {
		return authority{}, err
	}
	if !s.Enabled {
		return authority{}, api.ErrUnavailable
	}
	if !pinned || engine == "python" {
		// Enroll validates the complete source pin again in its write transaction.
		epoch = 0
	} else if !external || (engine != "go" && engine != "to_go") {
		return authority{}, api.ErrUnavailable
	}
	if _, set := owner["go_batch_handback_cursor"]; set {
		return authority{}, api.ErrUnavailable
	}
	auth, err := privacyAuthority(tx, hash, epoch)
	auth.uploadRamp = ramp
	return auth, err
}

// checkIntake applies the operator pause (absent, malformed or unreadable means closed), then
// the percentage to a first move only: an owner already in Go custody keeps its uploads on Go
// and is never parked by a ramp change.
func (s *Store) checkIntake(tx *docstore.Tx, uid string, ramp row, goOwner bool) (row, error) {
	intake, err := read(tx, "rollout_cohorts", "go-batch-intake")
	if err != nil {
		return nil, err
	}
	if s.IntakeOpen == nil || !s.IntakeOpen(intake) {
		return nil, api.ErrUnavailable
	}
	if goOwner {
		return ramp, nil
	}
	ramp, err = stageRamp(tx, ramp)
	if err != nil {
		return nil, err
	}
	if s.CheckRamp(ramp, uid, false) != nil {
		return nil, api.ErrUnavailable
	}
	return ramp, nil
}

func privacyAuthority(tx *docstore.Tx, hash string, epoch int64) (authority, error) {
	privacy, err := read(tx, "batch_pipeline_privacy", hash)
	if err != nil || epoch > 0 && privacy["go_batch_custody"] != true {
		return authority{}, api.ErrUnavailable
	}
	if denied(privacy, "blocked", "go_user_refused", "go_deleting", "go_deletion_refused") {
		return authority{}, api.ErrPrivacyBlocked
	}
	if denied(privacy, "purging") {
		// A protection change is erasing old batch state and then reopens. The phone
		// never sends a file again after a 409, so ask it to come back.
		return authority{}, api.ErrUnavailable
	}
	generation, ok := privacy["generation"].(int64)
	if _, present := privacy["generation"]; present && (!ok || generation < 0) {
		return authority{}, api.ErrUnavailable
	}

	return authority{epoch: epoch, generation: generation}, nil
}

// targetPolicy follows only server-owned merge redirects. A tombstone
// always wins, even if a failed cascade left the source row readable.
func targetPolicy(tx *docstore.Tx, user row, uid, conversation string) (string, string, error) {
	syncEnabled, hasSync := user["private_cloud_sync_enabled"]
	protection, hasProtection := user["data_protection_level"]
	if hasSync && syncEnabled != true || hasProtection && protection != "enhanced" && protection != "standard" {
		return "", "", api.ErrPrivacyBlocked
	}
	if user["migration_status"] != nil {
		return "", "", api.ErrUnavailable // Ends with the migration, like purging above.
	}
	if keys, exists := user["byok"]; exists {
		byok, valid := keys.(row)
		if !valid || denied(byok, "active") {
			return "", "", api.ErrUnavailable
		}
	}
	language := field[string](user, "language")
	if conversation != "" {
		target, id, err := resolveTarget(tx, uid, conversation)
		if err != nil {
			return "", "", err
		}
		conversation = id
		if l := field[string](target, "language"); l != "" {
			language = l
		}
	}
	language, err := gpuLanguage(language)
	return language, conversation, err
}

func resolveTarget(tx *docstore.Tx, uid, id string) (row, string, error) {
	seen := map[string]bool{}
	for len(seen) < 256 && id != "" && len(id) <= 256 && !strings.Contains(id, "/") && !seen[id] {
		seen[id] = true
		tomb, err := read(tx, "users", uid, "deleted_conversations", id)
		if err != nil {
			return nil, "", err
		}
		if tomb != nil {
			return nil, "", api.ErrPrivacyBlocked
		}
		target, err := read(tx, "users", uid, "conversations", id)
		if err != nil {
			return nil, "", err
		}
		if target == nil || denied(target, "uses_custom_stt") {
			return nil, "", api.ErrPrivacyBlocked
		}
		// A merged donor can retain its old lane owner. Check ownership on the survivor.
		if target["deleted"] == true {
			id = field[string](target, "sync_merged_into")
			continue
		}
		if target["record_lane_owner"] != nil {
			return nil, "", api.ErrUnavailable
		}
		if denied(target, "deleted", "discarded", "is_deleted") || target["deleted_at"] != nil {
			return nil, "", api.ErrPrivacyBlocked
		}
		return target, id, nil
	}
	return nil, "", api.ErrPrivacyBlocked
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

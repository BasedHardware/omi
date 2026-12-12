package paymentstore

import (
	"context"
	"crypto"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// FlagRule is the subset of rollout data needed by yearly pricing.
type FlagRule struct {
	Key, Payload                   string
	Active                         bool
	Rollout                        float64
	AllowUIDs, DenyUIDs, Platforms []string
}

type flagResult struct {
	Enabled bool
	Payload string
}

func (r FlagRule) evaluate(uid string) flagResult {
	// Yearly pricing evaluates flags without a client platform.
	if !r.Active || slices.Contains(r.DenyUIDs, uid) || (len(r.Platforms) > 0 && !slices.Contains(r.Platforms, "")) {
		return flagResult{}
	}
	enabled := slices.Contains(r.AllowUIDs, uid) || r.Rollout >= 100 || flagBucket(r.Key, uid) < r.Rollout/100
	return flagResult{Enabled: enabled, Payload: r.Payload}
}

// Flags supplies an immutable snapshot from the existing Omi flag store.
type Flags interface {
	Snapshot(context.Context, apix.Call) []FlagRule
}

// Access evaluates billing rollout membership and verifies existing BYOK enrollment.
type Access struct {
	store *Store
	flags Flags
}

// NewAccess binds billing admission data to the read-only adapters.
func NewAccess(store *Store, flags Flags) *Access { return &Access{store: store, flags: flags} }

var _ payments.Access = (*Access)(nil)

// PlayMember checks the private Android rollout in the configured environment.
func (a *Access) PlayMember(ctx context.Context, call apix.Call) (bool, error) {
	stage := a.store.config.RolloutStage
	switch stage {
	case "local", "dev", "prod", "offline":
	default:
		return false, nil
	}
	ref, err := docstore.Doc("rollout_cohorts", call.Tenant())
	if err != nil {
		return false, err
	}
	var row struct {
		Cohorts map[string]map[string]bool `firestore:"cohorts"`
	}
	err = a.store.readExternal(ctx, call, func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &row)
		return readErr
	})
	return row.Cohorts[stage]["android-play-billing"], err
}

// YearlyArm resolves the enrolled and mutually exclusive flag rules for this owner.
func (a *Access) YearlyArm(ctx context.Context, call apix.Call) string {
	if a.flags == nil {
		return ""
	}
	snapshot := a.flags.Snapshot(ctx, call)
	uid := call.Tenant()
	resolve := func(key string) flagResult {
		for _, rule := range snapshot {
			if rule.Key == key {
				return rule.evaluate(uid)
			}
		}
		return flagResult{}
	}
	rule := resolve("yearly-switch-price-test")
	if !rule.Enabled {
		return ""
	}
	excluded, valid := exclusiveRules(rule.Payload)
	if !valid {
		return ""
	}
	for _, key := range excluded {
		if resolve(key).Enabled {
			return ""
		}
	}
	arms := [...]string{"control", "first_year_199", "holdout"}
	index := int(flagBucket("yearly-switch-price-test-arm", uid) * float64(len(arms)))
	return arms[min(index, len(arms)-1)]
}

func exclusiveRules(payload string) ([]string, bool) {
	if payload == "" {
		return nil, true
	}
	var row map[string]json.RawMessage
	if err := json.Unmarshal([]byte(payload), &row); err != nil || row == nil {
		return nil, false
	}
	raw, exists := row["exclusive_with"]
	if !exists {
		return nil, true
	}
	var keys []string
	if err := json.Unmarshal(raw, &keys); err != nil || keys == nil || slices.Contains(keys, "") {
		return nil, false
	}
	return keys, true
}

func flagBucket(key, uid string) float64 {
	// PostHog uses SHA-1 for its rollout bucket. TLS links the standard SHA-1 implementation.
	hash := crypto.SHA1.New()
	_, _ = hash.Write([]byte(key + "." + uid))
	return float64(binary.BigEndian.Uint64(hash.Sum(nil))>>4) / float64(0xFFFFFFFFFFFFFFF)
}

// CheckBYOK verifies keys against active enrollment, without a heartbeat or cache write.
func (a *Access) CheckBYOK(ctx context.Context, call apix.Call, keys map[string]string) error {
	return a.store.read(ctx, call, func(tx docstore.TenantReadTx) error {
		var data map[string]any
		if _, err := tx.Get(nil, &data); err != nil {
			return err
		}
		state := field[map[string]any](data, "byok")
		lastSeen, ok := state["last_seen_at"].(time.Time)
		if state["active"] != true || !ok || a.store.clock.Now().Sub(lastSeen) > 7*24*time.Hour {
			return nil
		}
		fingerprints := field[map[string]any](state, "fingerprints")
		for _, provider := range slices.Sorted(maps.Keys(fingerprints)) {
			detail := a.byokRefusal(keys[provider], fingerprints[provider])
			if detail != "" {
				return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: detail + provider}
			}
		}
		return nil
	})
}

func (a *Access) byokRefusal(key string, fingerprint any) string {
	if key == "" {
		return "BYOK key header missing for enrolled provider: "
	}
	stored, valid := fingerprint.(string)
	if !valid {
		return "BYOK key fingerprint mismatch for provider: "
	}
	digest := sha256.Sum256([]byte(key))
	plain := []byte(hex.EncodeToString(digest[:]))
	if hmac.Equal(plain, []byte(stored)) {
		return ""
	}
	if pepper := a.store.config.BYOKPepper; pepper != "" {
		mac := hmac.New(sha256.New, []byte(pepper))
		mac.Write(plain)
		if hmac.Equal([]byte(hex.EncodeToString(mac.Sum(nil))), []byte(stored)) {
			return ""
		}
	}
	return "BYOK key fingerprint mismatch for provider: "
}

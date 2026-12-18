package main

import (
	"context"
	"crypto/sha256"
	"encoding/binary"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type routing struct {
	cfg  config
	docs *docstore.Store
}

type ownerID string

func (o ownerID) Tenant() string { return string(o) }
func (ownerID) Err() error       { return nil }

func (cfg config) buckets(_ string) []string {
	if cfg.derived != "" && cfg.derived != cfg.primary {
		return []string{cfg.primary, cfg.derived}
	}
	return []string{cfg.primary}
}

func (r routing) bucket(ctx context.Context, uid string) (string, error) {
	if !r.cfg.cache || r.cfg.derived == "" {
		return r.cfg.primary, nil
	}
	hash := sha256.Sum256([]byte("audio-archive:" + uid))
	if float64(binary.BigEndian.Uint64(hash[:]))/(1<<64)*100 < r.cfg.percent {
		return r.cfg.derived, nil
	}
	var row struct {
		Cohorts map[string]map[string]bool `firestore:"cohorts"`
	}
	err := r.docs.ReadTenant(ctx, ownerID(uid), func(tx docstore.TenantReadTx) error {
		row.Cohorts = nil
		_, e := tx.RolloutCohorts(&row)
		return e
	})
	if err != nil {
		return "", err
	}
	if row.Cohorts[r.cfg.stage]["audio-archive"] {
		return r.cfg.derived, nil
	}
	return r.cfg.primary, nil
}

func (r routing) cutover(tx *docstore.Tx, uid string) (bool, error) {
	if !r.cfg.cutover {
		return false, nil
	}
	ref, err := docstore.Doc("users", uid, "account_cutover", "state")
	if err != nil {
		return false, err
	}
	var row map[string]any
	found, err := tx.Get(ref, &row)
	return found && blocked(uid, row), err
}

// Neither merge schema carries an expected account generation. A task may
// never inherit a positive generation from an owner who has since moved.
func blocked(uid string, row map[string]any) bool {
	if row["uid"] != uid || row["schema_version"] != nil && row["schema_version"] != int64(1) {
		return true
	}
	for _, k := range []string{"account_generation", "api_generation", "ui_generation"} {
		if v, exists := row[k]; exists {
			n, ok := v.(int64)
			if !ok || n < 0 || k == "account_generation" && n != 0 {
				return true
			}
		}
	}
	state, exists := row["state"]
	return exists && state != "legacy" && state != "rolled_back_stranded"
}

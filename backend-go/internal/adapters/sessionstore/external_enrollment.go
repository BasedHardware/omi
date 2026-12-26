package sessionstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"math"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ExternalOwners transfers ordinary WAL admission between the production
// engines. The protected Step 0 owner never takes part in this protocol.
type ExternalOwners struct {
	Docs                 *docstore.Store
	Sessions             *Store
	Clock                clock.Clock
	Stage, ProtectedUID  string
	AccountWriterEnabled bool
}

// ExternalUpload is server-side preflight evidence. OrdinaryWAL excludes
// repairs, decode/release, coalesced uploads and recording targets. SessionReady
// means the shared session store, privacy authority and staging path are ready.
type ExternalUpload struct {
	ContentID                               string
	OrdinaryWAL, BatchEnabled, SessionReady bool
}

type externalRow = map[string]any

const externalFlag = "go_batch_external"
const cursorField = "go_batch_handback_cursor"
const rampKey = "go-batch-bucket-percent"

// IntakeDocument is the separate pause control. It is not part of the `_ramp`
// document, whose older readers reject any name they do not know.
const IntakeDocument = "go-batch-intake"

// ExternalIntakeOpen reports whether an operator has opened Go intake for
// production. A missing, malformed, mistyped or other-environment document is
// closed, so no deploy can resume intake by itself.
func ExternalIntakeOpen(doc map[string]any) bool {
	return doc["schema_version"] == int64(1) && doc["environment"] == "prod" && doc["open"] == true
}

func externalIntake(tx *docstore.Tx) error {
	_, doc, err := externalRead(tx, "rollout_cohorts", IntakeDocument)
	if err != nil {
		return err
	}
	if !ExternalIntakeOpen(doc) {
		return queue.ErrState
	}
	return nil
}

func (e ExternalOwners) valid(uid string) bool {
	return e.Stage == "prod" && e.Docs != nil && e.Sessions != nil &&
		uid != "" && uid != e.ProtectedUID && len(uid) <= 256 && utf8.ValidString(uid) &&
		strings.TrimSpace(uid) == uid && !strings.Contains(uid, "/") && !strings.HasPrefix(uid, "_ramp")
}

func externalRead(tx *docstore.Tx, collection, id string, more ...string) (docstore.Ref, externalRow, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return ref, nil, err
	}
	var fields externalRow
	exists, err := tx.Get(ref, &fields)
	if err != nil || !exists {
		return ref, nil, err
	}
	if fields == nil {
		fields = externalRow{}
	}
	return ref, fields, nil
}

func externalBucket(input string) float64 {
	sum := sha256.Sum256([]byte(input))
	return float64(binary.BigEndian.Uint32(sum[:4])) / 4294967296 * 100
}

func externalPercent(raw any) float64 {
	switch v := raw.(type) {
	case int64:
		if v >= 0 && v <= 100 {
			return float64(v)
		}
	case float64:
		if v >= 0 && v <= 100 {
			return v
		}
	}
	return -1 // A missing control must never authorize rollback.
}

func externalRamp(tx *docstore.Tx, uid string, rollback bool) error {
	_, ramp, err := externalRead(tx, "rollout_cohorts", "_ramp")
	if err != nil {
		return err
	}
	return CheckExternalRamp(ramp, uid, rollback)
}

// CheckExternalRamp checks the same snapshot for a first move to Go, or for
// an explicit-zero handback. The percentage never applies to an owner that is
// already to_go or go.
func CheckExternalRamp(ramp map[string]any, uid string, rollback bool) error {
	revision, ok := ramp["revision"].(int64)
	if !ok || revision < 0 || ramp["schema_version"] != int64(1) {
		return queue.ErrState
	}
	envs, hasEnvs := ramp["envs"].(externalRow)
	prod, hasProd := envs["prod"].(externalRow)
	percent, hasPercent := prod["percents"].(externalRow)
	if !hasEnvs || !hasProd || !hasPercent {
		return queue.ErrState
	}
	goPercent := externalPercent(percent[rampKey])
	if rollback {
		if goPercent != 0 {
			return queue.ErrState
		}
		return nil
	}
	// Batch and legacy share the unsalted bucket. Go uses a separate salt.
	batch := externalBucket(uid)
	if prod["legacy_sync"] != "dark" || batch >= externalPercent(percent["legacy-sync"]) ||
		batch >= externalPercent(percent["batch-pipeline"]) || externalBucket(rampKey+":"+uid) >= goPercent {
		return queue.ErrState
	}
	return nil
}

func externalPrivacy(tx *docstore.Tx, uid, hash string, enroll, requireCustody bool) (docstore.Ref, int64, error) {
	ref, privacy, err := externalRead(tx, "batch_pipeline_privacy", hash)
	if err != nil {
		return ref, 0, err
	}
	_, user, err := externalRead(tx, "users", uid)
	if err != nil {
		return ref, 0, err
	}
	protection, set := user["data_protection_level"]
	if len(user) == 0 || user["migration_status"] != nil || set && protection != "standard" && protection != "enhanced" {
		return ref, 0, queue.ErrState
	}
	for _, key := range []string{"blocked", "purging", "go_deleting", "go_deletion_refused", "go_user_refused"} {
		if value, present := privacy[key]; present && value != false {
			return ref, 0, queue.ErrState
		}
	}
	generation, valid := privacy["generation"].(int64)
	if _, present := privacy["generation"]; present && (!valid || generation < 0) {
		return ref, 0, queue.ErrState
	}
	if enroll && !externalPolicy(user) || requireCustody && privacy["go_batch_custody"] != true {
		return ref, 0, queue.ErrState
	}
	return ref, generation, nil
}

// storageOff reads the owner's cloud storage setting. It is on until they switch it off.
func storageOff(user externalRow) bool {
	enabled, set := user["private_cloud_sync_enabled"]
	return set && enabled != true
}

func externalPolicy(user externalRow) bool {
	if storageOff(user) {
		return false
	}
	if raw, set := user["byok"]; set {
		byok, ok := raw.(externalRow)
		active, present := byok["active"]
		return ok && (!present || active == false)
	}
	return true
}

// Enroll claims an unowned upload atomically with the account notification
// marker. Replaying the claim returns the same epoch. The intake must still
// recheck the pin and privacy at admission, including after a lost reply.
func (e ExternalOwners) Enroll(ctx context.Context, live docstore.Live, upload ExternalUpload) (int64, error) {
	uid := live.Tenant()
	if !e.valid(uid) || !e.AccountWriterEnabled || !upload.OrdinaryWAL || !upload.BatchEnabled ||
		!upload.SessionReady || !ValidKey(session.IdempotencyKey(upload.ContentID)) {
		return 0, queue.ErrState
	}
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
	var epoch int64
	err := e.Docs.Fenced(ctx, live, uid, func(tx *docstore.Tx) error {
		if intakeErr := externalIntake(tx); intakeErr != nil {
			return intakeErr
		}
		ref, owner, readErr := externalRead(tx, "batch_pipeline_prod_owners", hash)
		if readErr != nil {
			return readErr
		}
		replay := owner["batch_engine"] == "to_go" || owner["batch_engine"] == "go"
		if err := externalFirstMove(tx, uid, replay); err != nil {
			return err
		}
		_, prior, err := externalRead(tx, "users", uid, "sync_content_ledger", upload.ContentID)
		if err != nil {
			return err
		}
		if prior != nil {
			return ErrReceiptConflict
		}
		privacy, _, err := externalPrivacy(tx, uid, hash, true, replay)
		if err != nil {
			return err
		}
		epoch, err = claimExternal(tx, ref, owner)
		if err != nil {
			return err
		}
		if replay {
			return nil
		}
		return tx.Merge(privacy, externalRow{"go_batch_custody": true})
	})
	if err != nil {
		return 0, err
	}
	return epoch, nil
}

// externalFirstMove applies the percentage to a first move only. An owner already
// in Go custody is stopped by the pause alone.
func externalFirstMove(tx *docstore.Tx, uid string, replay bool) error {
	if replay {
		return nil
	}
	// An upload Python already answered 202 and is holding must drain on Python first: moving the
	// owner now would strand it behind a Go pin (as begin_go_handoff refuses in Python).
	_, quota, err := externalRead(tx, "batch_pipeline_prod_coalesce_quota", "global")
	if err != nil {
		return err
	}
	var owners map[string]any
	if raw, set := quota["owners"]; set {
		var ok bool
		if owners, ok = raw.(map[string]any); !ok {
			return queue.ErrState
		}
	}
	if held(owners[fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))]) {
		return queue.ErrState
	}
	return externalRamp(tx, uid, false)
}

func held(count any) bool {
	switch n := count.(type) {
	case int64:
		return n != 0
	case int:
		return n != 0
	case float64:
		return n != 0
	}
	return false
}

func claimExternal(tx *docstore.Tx, ref docstore.Ref, owner externalRow) (int64, error) {
	engine, hasEngine := owner["batch_engine"]
	raw, hasEpoch := owner["batch_engine_epoch"]
	epoch, ok := raw.(int64)
	if _, present := owner[cursorField]; present || hasEngine != hasEpoch || hasEpoch && (!ok || epoch <= 0) {
		return 0, queue.ErrState
	}
	if engine == "to_go" || engine == "go" {
		if owner[externalFlag] != true || epoch == math.MaxInt64 {
			return 0, queue.ErrState
		}
		return epoch, nil
	}
	// Reserve room for both the new Go epoch and its eventual handback.
	if _, set := owner[externalFlag]; set || hasEngine && engine != "python" || epoch >= math.MaxInt64-1 {
		return 0, queue.ErrState
	}
	return epoch + 1, tx.Merge(ref, externalRow{"batch_engine": "to_go", "batch_engine_epoch": epoch + 1,
		externalFlag: true, "handoff_started_at": docstore.ServerTimestamp})
}

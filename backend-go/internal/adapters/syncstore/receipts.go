package syncstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"strings"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Receipts reads private raw-live listings and the corresponding committed frame tables.
type Receipts struct {
	Docs          *docstore.Store
	Objects       *gcs.ObjectsService
	Bucket        string
	Codec         crypt.Codec
	FramedPercent float64
	Gate          synchttp.Experiments
}

// Ranges authorizes the probe before starting the three-second pack lookup.
func (r Receipts) Ranges(ctx context.Context, c apix.Call, q synchttp.Sparse) ([][2]int64, error) {
	uid := c.Tenant()
	if allowed, err := r.checkRead(ctx, c, q); err != nil || !allowed {
		return nil, err
	}
	deadline, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	return r.list(deadline, uid, q)
}

func (r Receipts) checkRead(ctx context.Context, c apix.Call, q synchttp.Sparse) (bool, error) {
	uid := c.Tenant()
	h := sha256.Sum256([]byte("audio-custody:" + uid))
	framed := r.FramedPercent <= 100 && float64(binary.BigEndian.Uint64(h[:8]))/18446744073709551616*100 < r.FramedPercent
	if !framed && !r.Gate.Enabled(ctx, c, "shared_capture_receipts") {
		return false, nil
	}
	allowed := false
	err := r.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		user, _, e := readReceiptRow(tx, "users", uid)
		if e != nil {
			return e
		}
		enabled, exists := user["private_cloud_sync_enabled"]
		allowed = !exists || enabled == true
		return nil
	})
	if err != nil || !allowed {
		return false, err
	}
	if err = r.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error { return receiptPrivacy(tx, uid, q.Conversation) }); err != nil {
		return false, err
	}
	return true, nil
}

func readReceiptRow(tx *docstore.Tx, col, id string, parts ...string) (map[string]any, bool, error) {
	ref, err := docstore.Doc(col, id, parts...)
	if err != nil {
		return nil, false, err
	}
	var data map[string]any
	ok, err := tx.Get(ref, &data)
	return data, ok, err
}

var errHidden = fmt.Errorf("unavailable conversation: %w", synchttp.ErrPrivacyBlocked)

func receiptPrivacy(tx *docstore.Tx, uid, id string) error {
	_, err := batchPrivacy(tx, uid, []string{id}, nil)
	return err
}

func batchPrivacy(tx *docstore.Tx, uid string, ids []string, generation *int64) (string, error) {
	privacy, _, err := readReceiptRow(tx, "batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
	if err != nil {
		return "", err
	}
	return checkBatchPrivacy(tx, uid, ids, generation, privacy)
}

func checkBatchPrivacy(tx *docstore.Tx, uid string, ids []string, generation *int64, privacy map[string]any) (string, error) {
	user, exists, err := readReceiptRow(tx, "users", uid)
	if err != nil {
		return "", err
	}
	level, known := user["data_protection_level"]
	if !exists || known && level != "standard" && level != "enhanced" || user["migration_status"] != nil {
		return "", synchttp.ErrPrivacyBlocked
	}
	current, present := privacy["generation"]
	if !present {
		current = int64(0)
	}
	if truth(privacy["blocked"]) || truth(privacy["purging"]) || generation != nil && current != *generation {
		return "", synchttp.ErrPrivacyBlocked
	}
	cloud, configured := user["private_cloud_sync_enabled"]
	verified := map[string]bool{}
	for _, id := range ids {
		if err = checkRedirects(tx, uid, id, !configured || truth(cloud), verified); err != nil {
			return "", err
		}
	}
	if level == "standard" {
		return "standard", nil
	}
	return "enhanced", nil
}

func checkRedirects(tx *docstore.Tx, uid, id string, enabled bool, verified map[string]bool) error {
	chain := map[string]bool{}
	for !chain[id] {
		if exists, seen := verified[id]; seen {
			return redirectTarget(exists, len(chain) > 0)
		}
		if !validConversation(id) || len(verified) >= 256 {
			return synchttp.ErrPrivacyBlocked
		}
		row, exists, err := readConversation(tx, uid, id)
		if err != nil {
			return err
		}
		if err = redirectTarget(exists, len(chain) > 0); err != nil {
			return err
		}
		verified[id] = exists
		if recordingDenied(row, enabled) {
			return errHidden
		}
		if !truth(row["deleted"]) {
			return nil
		}
		chain[id] = true
		target, ok := row["sync_merged_into"].(string)
		if !ok || target == "" {
			return errHidden
		}
		id = target
	}
	return synchttp.ErrPrivacyBlocked
}

func truth(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case []any:
		return len(x) != 0
	case map[string]any:
		return len(x) != 0
	default:
		return true
	}
}

func recordingDenied(row map[string]any, enabled bool) bool {
	return row["record_lane_owner"] == "batch_live_v1" && (!enabled || truth(row["uses_custom_stt"]) || !truth(row["private_cloud_sync_enabled"]))
}

func validConversation(id string) bool {
	return id != "" && !strings.Contains(id, "/") && len(id) <= 256
}

func readConversation(tx *docstore.Tx, uid, id string) (map[string]any, bool, error) {
	_, deleted, err := readReceiptRow(tx, "users", uid, "deleted_conversations", id)
	if err != nil {
		return nil, false, err
	}
	if deleted {
		return nil, false, errHidden
	}
	return readReceiptRow(tx, "users", uid, "conversations", id)
}

func redirectTarget(exists, redirected bool) error {
	if redirected && !exists {
		return synchttp.ErrPrivacyBlocked
	}
	return nil
}

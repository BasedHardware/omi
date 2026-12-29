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
		user, exists, e := readReceiptRow(tx, "users", uid)
		if e != nil {
			return e
		}
		enabled, configured := user["private_cloud_sync_enabled"]
		allowed = !configured || enabled == true
		if !allowed {
			return nil
		}
		if !exists {
			return synchttp.ErrPrivacyBlocked
		}
		return receiptPrivacy(tx, uid, q.Conversation, user)
	})
	return allowed, err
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

func receiptPrivacy(tx *docstore.Tx, uid, id string, user map[string]any) error {
	privacy, _, err := readReceiptRow(tx, "batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
	if err != nil {
		return err
	}
	level, known := user["data_protection_level"]
	if known && level != "standard" && level != "enhanced" || user["migration_status"] != nil {
		return synchttp.ErrPrivacyBlocked
	}
	if truth(privacy["blocked"]) || truth(privacy["purging"]) {
		return synchttp.ErrPrivacyBlocked
	}
	return checkRedirects(tx, uid, id)
}

func checkRedirects(tx *docstore.Tx, uid, id string) error {
	chain := map[string]bool{}
	for !chain[id] {
		if !validConversation(id) || len(chain) >= 256 {
			return synchttp.ErrPrivacyBlocked
		}
		row, exists, err := readConversation(tx, uid, id)
		if err != nil {
			return err
		}
		if err = redirectTarget(exists, len(chain) > 0); err != nil {
			return err
		}

		if recordingDenied(row) {
			return synchttp.ErrPrivacyBlocked
		}
		if !truth(row["deleted"]) {
			return nil
		}
		chain[id] = true
		target, ok := row["sync_merged_into"].(string)
		if !ok || target == "" {
			return synchttp.ErrPrivacyBlocked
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

func recordingDenied(row map[string]any) bool {
	return row["record_lane_owner"] == "batch_live_v1" && (truth(row["uses_custom_stt"]) || !truth(row["private_cloud_sync_enabled"]))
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
		return nil, false, synchttp.ErrPrivacyBlocked
	}
	return readReceiptRow(tx, "users", uid, "conversations", id)
}

func redirectTarget(exists, redirected bool) error {
	if redirected && !exists {
		return synchttp.ErrPrivacyBlocked
	}
	return nil
}

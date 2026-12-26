package userstailstore

import (
	"crypto/sha256"
	"encoding/binary"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func delayedSlot(uid string, row doc) time.Time {
	started := field[time.Time](row, "post_window_started_at")
	if row["post_window"] != true || started.IsZero() {
		return time.Time{}
	}
	digest := sha256.Sum256([]byte(uid))
	offset := int64(binary.BigEndian.Uint32(digest[:4])) % 86400
	earliest := started.Add(10*time.Minute).Unix() + 1
	slot := time.Unix(earliest+((offset-earliest)%86400+86400)%86400, 0).UTC()
	if slot.After(started.Add(24 * time.Hour)) {
		return slot.Add(-24*time.Hour + 10*time.Minute)
	}
	return slot
}

func schedule(row, fields doc, due time.Time) {
	if row["post_window"] == true {
		fields["post_window_due_at"], fields["due_at"] = due, docstore.DeleteField
	} else {
		fields["due_at"] = due
	}
}

func sameArm(row doc) bool {
	prior := field[doc](row, "progress_arm")
	if len(prior) != 2 {
		return false
	}
	for _, k := range []string{"armed_at", "arm_revision"} {
		old, ok := prior[k]
		if !ok {
			return false
		}
		switch x := old.(type) {
		case nil, string, time.Time, int64:
			if x != row[k] {
				return false
			}
		default:
			return false
		}
	}
	return true
}

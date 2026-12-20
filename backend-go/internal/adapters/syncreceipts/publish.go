package syncreceipts

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Publish leaves Python's one-hour completion note before waking current subscribers.
// The caller has checked receipt_long_poll and terminal status under the same owner.
func Publish(ctx context.Context, redis *redisx.Client, stage, owner, handle string) error {
	key := Waiter{Stage: stage}.key
	if err := redis.SetEX(ctx, key("sync_receipt_done:"+owner+":"+handle), "1", time.Hour); err != nil {
		return err
	}
	_, err := redis.Do(ctx, "PUBLISH", key("sync_receipt_ready:"+owner), handle)
	return err
}

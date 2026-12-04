package main

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	replayOwners = "batch_pipeline_local_owners"
	replayLedger = "sync_content_ledger_local"
)

// kernelQueueFixture bridges the remaining external settlement seam.
type kernelQueueFixture struct {
	queue      *queue.Store
	commit     queue.NewJob
	retry      bool
	terminal   bool
	waitScript bool
}

func (f kernelQueueFixture) SettleExternalTx(ctx context.Context, tx pgx.Tx, owner, key string, token int64, _ queue.Outcome) error {
	if f.retry {
		tag, err := tx.Exec(ctx, `UPDATE queue_jobs SET state='ready',ready_at=clock_timestamp()+CASE WHEN $4 THEN interval '1 day' ELSE interval '0' END,
			lease_until=NULL, intent=NULL, intent_transient=false, attempts=greatest(attempts-1,0)
			WHERE uid=$1 AND job_key=$2 AND lease_token=$3 AND state='leased' AND lease_until>clock_timestamp()`, owner, key, token, f.waitScript)
		if err == nil && tag.RowsAffected() != 1 {
			return queue.ErrLease
		}
		return err
	}
	tag, err := tx.Exec(ctx, `UPDATE queue_jobs SET state='completed',outcome='success',ready_at=NULL,lease_until=NULL,
        intent=NULL,intent_transient=false,step=$4
        WHERE uid=$1 AND job_key=$2 AND lease_token=$3 AND state='leased' AND lease_until>clock_timestamp()`,
		owner, key, token, batch.StepSettled)
	if err != nil {
		return err
	}
	if tag.RowsAffected() != 1 {
		return queue.ErrLease
	}
	if f.terminal {
		return nil
	}
	return f.queue.EnqueueBatchTx(ctx, tx, owner, []queue.NewJob{f.commit})
}

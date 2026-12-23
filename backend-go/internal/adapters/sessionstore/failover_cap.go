package sessionstore

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Dollars per audio hour, from the served BATCH_VENDOR_ROUTE_TABLE.
const (
	modulateUSDPerHour = 0.06
	sonioxUSDPerHour   = 0.12
)

// failoverHold is how long a chunk waits before it asks the cap again, so a
// raised cap or a new UTC day takes effect within the hour.
const failoverHold = time.Hour

const failoverSpentToday = `CASE WHEN vendor_failover_day=(statement_timestamp() AT TIME ZONE 'UTC')::date
	THEN COALESCE(vendor_failover_usd,0) ELSE 0 END`

// ReserveFailover charges a send that follows a failed one to the day's cap, before
// its grant. Other sends pass free: a first send, and Soniox after Modulate found no
// words in audio the GPU failed. Python paid for those same sends, so they are only
// counted. Over the cap the chunk goes back to pending without using an attempt, and
// false is returned. The charge stands even if the send is then refused, so the total
// never understates spend.
func (s *Store) ReserveFailover(ctx context.Context, a queue.Admitting, held Lease, capUSD float64) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	c := held.Chunk
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return false, session.ErrInvalid
	}
	if meta.VendorJob != "" { // already paid for, and counted when it was sent
		return true, nil
	}
	rate := modulateUSDPerHour
	if c.Route == session.Soniox {
		rate = sonioxUSDPerHour
	}
	cost := (c.CaptureEnd - c.CaptureStart) / 3600 * rate
	// Soniox tried again after an outage follows a failed send too.
	retried := c.Route == session.Soniox && meta.GPUHandover != nil && held.Attempt > 1
	if meta.VendorResend == "" && !retried {
		if meta.GPUHandover != nil && s.observeSecondTranscriber != nil {
			s.observeSecondTranscriber(c.Route, cost)
		}
		return true, nil
	}
	tag, err := s.pool.Exec(ctx, `UPDATE queue_settings SET vendor_failover_usd=`+failoverSpentToday+`+$1::float8,
		vendor_failover_day=(statement_timestamp() AT TIME ZONE 'UTC')::date
		WHERE singleton AND `+failoverSpentToday+`+$1::float8<=$2::float8`, cost, capUSD)
	if err != nil || tag.RowsAffected() == 1 {
		return err == nil, err
	}
	waiting, err := s.release(ctx, a, c.Key, held.Reservation(), failoverHold, 1)
	if waiting && err == nil && s.observeFailoverHeld != nil {
		s.observeFailoverHeld()
	}
	return false, err
}

// FailoverSpend is the day's reserved dollars across every worker.
func (s *Store) FailoverSpend(ctx context.Context) (float64, error) {
	var spent float64
	err := s.pool.QueryRow(ctx, "SELECT "+failoverSpentToday+" FROM queue_settings WHERE singleton").Scan(&spent)
	return spent, err
}

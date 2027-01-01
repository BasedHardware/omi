package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

// Reserve the entire day of compute up front for six pods, including idle
// time. Like POD_HOUR_USD in the saver, this is a planning allowance for
// two vCPUs on existing nodes, not a measurement of the node bill.
const (
	podHourMilliUSD  = 40
	fleetDayMilliUSD = 6 * 24 * podHourMilliUSD
)

// ReserveAudio issues one nonrefundable milli-dollar. A lost reply burns
// the grant. Date and time left both come from the database, never the pod.
func (s *Store) ReserveAudio(ctx context.Context) (int, error) {
	var seconds int
	err := s.pool.QueryRow(ctx, `WITH clock AS (
        SELECT statement_timestamp() AT TIME ZONE 'UTC' AS stamp
    )
    INSERT INTO session_audio_spend AS b (singleton,utc_day,milli_usd)
    SELECT true,stamp::date,1 FROM clock
    ON CONFLICT (singleton) DO UPDATE SET
        utc_day=excluded.utc_day,
        milli_usd=CASE WHEN b.utc_day=excluded.utc_day THEN b.milli_usd+1 ELSE 1 END
    WHERE b.utc_day<excluded.utc_day OR (b.utc_day=excluded.utc_day AND
        b.milli_usd < (CASE WHEN excluded.utc_day<DATE '2027-01-12' THEN 30000 ELSE 20000 END)-$1)
    RETURNING floor(extract(epoch FROM (utc_day+1)::timestamp-(SELECT stamp FROM clock)))::int`, fleetDayMilliUSD).Scan(&seconds)
	if errors.Is(err, pgx.ErrNoRows) {
		return 0, nil
	}
	return seconds, err
}

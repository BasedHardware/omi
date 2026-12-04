package shadowsink

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
)

// Summary contains anonymous counts by comparison and verdict. P1, P2, and P4 count
// units. P3 counts uploads. Comparisons without sufficient evidence are listed separately.
type Summary struct {
	Verdicts   map[string]map[string]int64 `json:"verdicts"`
	Unmeasured []string                    `json:"unmeasured"`
}

// Report reads aggregate evidence from one Postgres snapshot. A receipt can precede the
// queue's terminal write, so use the queue's outcome for completed dispositions.
func (s *Sink) Report(ctx context.Context) (Summary, error) {
	rows, err := s.pool.Query(ctx, reportSQL, batchunit.Kind)
	if err != nil {
		return Summary{}, dbError("query shadow verdicts", err)
	}
	report := Summary{
		Verdicts: map[string]map[string]int64{"P1": {}, "P2": {}, "P3": {}, "P4": {}},
		// The slice has no Go conversation assignment, and erasure removes its evidence.
		Unmeasured: []string{"P5", "P6"},
	}
	var check, verdict string
	var count int64
	_, err = pgx.ForEachRow(rows, []any{&check, &verdict, &count}, func() error {
		report.Verdicts[check][verdict] = count
		return nil
	})
	if err != nil {
		return Summary{}, dbError("read shadow verdicts", err)
	}
	return report, nil
}

// Python state sources: merge.py:980 (committed), owner_cancel.py:44-48 (hold,
// quarantine and dead), and provider_stt.py:492 (vendor hold).
const reportSQL = `
	WITH keys AS (
		SELECT owner, unit FROM shadow_units
		UNION SELECT owner, unit FROM shadow_go_decisions
		UNION SELECT owner, unit FROM python_observations WHERE job_exists IS NOT NULL
	), evidence AS (
		SELECT keys.owner, a.content_key, p.job_exists, p.vendor_attempts, p.route AS py_route, q.meta->>'route' AS go_route,
			CASE
				WHEN p.state='committed' AND p.job_exists THEN 'done'
				WHEN p.state='dead' AND p.job_exists THEN 'failed'
				WHEN (p.held OR p.state IN ('held','quarantined','allowance_held','vendor_held'))
					AND p.job_exists THEN 'held'
			END AS py_disposition,
			CASE
				WHEN q.outcome='success' THEN 'done'
				-- Go parks with python_held exactly when Python holds the unit (pythonbatch
				-- ResultSpeech), so that park is a hold, not a failure.
				WHEN q.state='parked' AND q.reason='python_held' THEN 'held'
				WHEN q.outcome IN ('failure','expired_unfunded') THEN 'failed'
				WHEN q.custody_deadline IS NOT NULL THEN 'held'
			END AS go_disposition,
			q.audio_seconds,
			(q.meta->>'byok' = 'true' OR q.meta->>'already_paid' = 'true') IS TRUE AS exempt,
			CASE WHEN q.outcome='success' AND d.operation IS NOT NULL
				THEN CASE WHEN q.meta->>'already_paid'='true' THEN 0 ELSE 1 END
			END AS operations
		FROM keys
		LEFT JOIN shadow_units a USING (owner, unit)
		LEFT JOIN shadow_go_decisions d USING (owner, unit)
		LEFT JOIN queue_jobs q ON q.uid=keys.owner AND q.kind=$1
			AND q.job_key='bshadow:' || keys.owner || '/' || keys.unit
		LEFT JOIN LATERAL (
			SELECT job_exists, state, held, vendor_attempts, route
			FROM python_observations p
			WHERE p.owner=keys.owner AND p.unit=keys.unit AND p.job_exists IS NOT NULL
			ORDER BY update_time DESC, observation_seq DESC LIMIT 1
		) p ON true
	), speech AS (
		SELECT owner, content_key, count(*) AS units,
			count(*) FILTER (WHERE go_disposition IN ('done','failed')) AS settled,
			sum(CASE WHEN go_disposition='done' AND NOT exempt THEN audio_seconds ELSE 0 END) AS seconds
		FROM evidence WHERE content_key IS NOT NULL
		GROUP BY owner, content_key
	), verdicts AS (
		SELECT 'P1' AS comparison, CASE
			WHEN py_disposition IS NOT NULL AND go_disposition IS NOT NULL THEN 'match'
			WHEN py_disposition IS NOT NULL THEN 'go_missing'
			WHEN job_exists=false AND go_disposition IS NOT NULL THEN 'py_missing'
			ELSE 'pending'
		END AS verdict FROM evidence
		UNION ALL
		SELECT 'P2', CASE
			WHEN py_disposition IS NULL OR go_disposition IS NULL THEN 'pending'
			WHEN py_disposition=go_disposition THEN 'match'
			ELSE 'disp_diff'
		END FROM evidence
		UNION ALL
		SELECT 'P3', CASE
			WHEN NOT (l.usage_seconds >= 0 AND l.usage_seconds < 'Infinity'::float8) THEN 'pending'
			WHEN l.usage_seconds IS NULL OR l.expected_units=0 OR s.units IS NULL
				OR s.units<>l.expected_units OR s.settled<>s.units THEN 'pending'
			-- Compare the round-trip decimal values so float addition cannot round
			-- an exact 1 ms difference below the inclusive boundary.
			WHEN abs(s.seconds::text::numeric - l.usage_seconds::text::numeric)<=0.001 THEN 'match'
			ELSE 'speech_diff'
		END FROM shadow_ledger l LEFT JOIN speech s USING (owner, content_key)
		UNION ALL
		SELECT 'P4', CASE
			WHEN operations IS NULL OR job_exists IS DISTINCT FROM true OR py_disposition IS NULL
				OR coalesce(py_route, '')='' OR coalesce(go_route, '')='' THEN 'pending'
			WHEN py_route<>'provider' OR go_route<>'provider' THEN
				CASE WHEN py_route=go_route THEN 'pending' ELSE 'route_diff' END
			WHEN operations < vendor_attempts THEN 'go_fewer'
			WHEN operations > vendor_attempts THEN 'go_more'
			ELSE 'match'
		END FROM evidence
	)
	SELECT comparison, verdict, count(*) FROM verdicts GROUP BY comparison, verdict
`

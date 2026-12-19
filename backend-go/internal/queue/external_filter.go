package queue

import (
	"context"
	"errors"
	"fmt"
	"math"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue/rules"
)

// ExternalLeaseOptions limits claims by an external worker.
type ExternalLeaseOptions struct {
	// MaxAudioSeconds is the inclusive ceiling for NewJob.AudioDuration.
	// Zero disables the duration filter. With a ceiling, jobs must have a
	// positive recorded duration to be eligible.
	MaxAudioSeconds float64
}

// LeaseExternalWithOptions claims work like LeaseExternal, applying the duration
// filter before leasing. Use kinds to allow only the priority classes the caller
// serves when those classes are represented by separate kinds.
func (s *Store) LeaseExternalWithOptions(ctx context.Context, kinds []string, n int, opts ExternalLeaseOptions) ([]Leased, error) {
	ceiling := opts.MaxAudioSeconds
	if ceiling == 0 {
		return s.LeaseExternal(ctx, kinds, n)
	}
	if ceiling < 0 || math.IsNaN(ceiling) || math.IsInf(ceiling, 0) {
		return nil, fmt.Errorf("%w: invalid external audio ceiling", ErrState)
	}
	for _, kind := range kinds {
		if _, ok := s.kinds.kinds[kind]; !ok {
			return nil, fmt.Errorf("%w: kind %q", ErrUndeclared, kind)
		}
	}
	if len(kinds) == 0 || n <= 0 {
		return nil, nil
	}
	req := claimRequest{can: s.kinds.pairs(kinds)}
	var leased []Leased
	for len(leased) < n {
		job, err := s.claimWithinAudioCeiling(ctx, req, ceiling)
		switch {
		case errors.Is(err, ErrAbsent):
			return leased, nil
		case errors.Is(err, ErrDeferred), errors.Is(err, errRescheduled):
			continue
		case err != nil:
			return leased, err
		}
		leased = append(leased, Leased{Job: job, ReconcileCause: job.intent})
	}
	return leased, nil
}

// The duration predicate precedes both candidate limits. An ordered lane picks
// its head first, then tests it for eligibility, so later jobs cannot jump it.
const externalCandidate = `
 SELECT ` + columns + ` FROM queue_tenants t
 CROSS JOIN LATERAL (
   SELECT ` + rawColumns + `
   FROM (
     SELECT job_key,ready_at FROM (SELECT u.job_key,u.ready_at FROM queue_jobs u
       WHERE u.uid=t.uid AND u.ready_at <= statement_timestamp()
         AND (u.order_key IS NULL OR u.state='parked') AND (u.kind,u.format)` + inSupported + `
         AND u.audio_seconds > 0 AND u.audio_seconds <= $3
       ORDER BY u.ready_at,u.job_key LIMIT 1 FOR UPDATE OF u SKIP LOCKED) unordered
     UNION ALL
     SELECT job_key,ready_at FROM (SELECT o.job_key,o.ready_at FROM queue_lanes l
       JOIN queue_jobs o ON o.job_key=COALESCE(
         (SELECT h.job_key FROM queue_jobs h
           WHERE h.uid=l.uid AND h.kind=l.kind AND h.order_key=l.order_key AND h.lane_head),
         (SELECT p.job_key FROM queue_jobs p
           WHERE p.uid=l.uid AND p.kind=l.kind AND p.order_key=l.order_key
             AND p.state NOT IN ('parked','completed')
           ORDER BY p.order_at,p.order_sub_us,p.order_sort,p.job_key LIMIT 1)
       )
       WHERE l.uid=t.uid AND l.kind=ANY($1) AND o.ready_at <= statement_timestamp()
         AND (o.kind,o.format)` + inSupported + `
         AND o.audio_seconds > 0 AND o.audio_seconds <= $3
       ORDER BY o.ready_at,o.job_key LIMIT 1 FOR UPDATE OF o SKIP LOCKED) ordered
   ) available JOIN queue_jobs q USING (job_key)
   WHERE q.ready_at <= statement_timestamp()
   ORDER BY available.ready_at,available.job_key LIMIT 1 FOR UPDATE OF q SKIP LOCKED
 ) j
 WHERE t.check_after<=statement_timestamp() AND EXISTS (
   SELECT 1 FROM queue_jobs d WHERE d.uid=t.uid AND d.ready_at<=statement_timestamp() AND d.kind=ANY($1)
 )
 ORDER BY t.last_claim,t.uid LIMIT 1 FOR UPDATE OF t SKIP LOCKED`

func (s *Store) claimWithinAudioCeiling(ctx context.Context, req claimRequest, ceiling float64) (Job, error) {
	var (
		job   Job
		after verdict
	)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		candidate, err := scan(tx.QueryRow(ctx, externalCandidate, req.can.kinds, req.can.formats, ceiling))
		if err != nil {
			return err
		}
		job, after, err = s.leaseExternalCandidate(ctx, tx, req, candidate)
		return err
	})
	if err != nil {
		return Job{}, err
	}
	return job, after.err()
}

// Finish an ordinary scheduled claim using the same locks, decisions and writes
// as claimTx. A filtered external worker has no direct-resume key or secret.
func (s *Store) leaseExternalCandidate(ctx context.Context, tx pgx.Tx, req claimRequest, job Job) (Job, verdict, error) {
	after, err := lockCandidate(ctx, tx, req, job)
	if after != proceed || err != nil {
		return Job{}, after, err
	}
	if job.State == StateParked {
		return Job{}, rescheduled, requeueParked(ctx, tx, job.Key)
	}
	action := rules.OnClaim(rules.Claimed{
		Leased:       job.State == StateLeased,
		Blocked:      job.State == StateBlocked,
		Gated:        job.Gated,
		Initializing: job.Initializing,
		HasIntent:    job.intent != nil,
		Attempts:     job.Attempts,
		MaxAttempts:  s.cfg.MaxAttempts,
	})
	if action == rules.ClaimReblock {
		return Job{}, rescheduled, s.reblock(ctx, tx, job.Key)
	}
	leased, err := s.lease(ctx, tx, req, job, action)
	return leased, proceed, err
}

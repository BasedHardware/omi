package queue

import (
	"context"
	"errors"
	"fmt"
)

// Leased is a claim handed to an external worker. Job.Token fences all subsequent writes.
// ReconcileCause is set when the worker must recover prior work without starting it again.
type Leased struct {
	Job
	ReconcileCause *Cause
}

// LeaseExternal claims up to n due jobs of the named kinds without launching handlers.
// Each claim commits independently. If a later claim fails, the claims returned with the
// error are still held and must be handled by the caller.
func (s *Store) LeaseExternal(ctx context.Context, kinds []string, n int) ([]Leased, error) {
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
		r, err := s.claim(ctx, req)
		switch {
		case errors.Is(err, ErrAbsent):
			return leased, nil
		case errors.Is(err, ErrDeferred), errors.Is(err, errRescheduled):
			continue
		case err != nil:
			return leased, err
		}
		leased = append(leased, Leased{Job: r.job, ReconcileCause: r.job.intent})
	}
	return leased, nil
}

// RenewExternal extends an external claim only while its token is current and unexpired.
func (s *Store) RenewExternal(ctx context.Context, key string, token int64) error {
	return s.renew(ctx, lease{key: key, token: token})
}

// SettleExternal applies a job outcome under the current lease. Exhaustion uses the
// queue's normal Park resolution. A tenant-wide Hold requires a local handler.
func (s *Store) SettleExternal(ctx context.Context, key string, token int64, o Outcome) error {
	job, err := scan(s.pool.QueryRow(ctx, "SELECT "+columns+` FROM queue_jobs j
WHERE j.job_key=$1 AND j.lease_token=$2 AND j.state='leased' AND j.lease_until > clock_timestamp()`, key, token))
	if errors.Is(err, ErrAbsent) {
		return ErrLease
	}
	if err != nil {
		return err
	}
	if o == nil {
		return ErrState
	}
	if y, ok := o.(yield); ok && y.mode == yieldTenant {
		// Hold pauses the tenant before the existing outcome checks the lease.
		// Keep that operation off the external settlement surface.
		return ErrState
	}
	r := &Run{
		job: job, lease: lease{tenant: job.Tenant, key: key, token: token}, store: s, handler: externalHandler{},
	}
	return o.apply(ctx, r)
}

type externalHandler struct{}

func (externalHandler) Work(context.Context, *Run) Outcome { return Abort() }

func (externalHandler) Exhausted(context.Context, *Reconcile) Resolution { return Park() }

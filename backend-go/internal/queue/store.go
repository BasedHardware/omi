package queue

import (
	"context"
	"fmt"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

const (
	// The three advisory-lock namespaces. Tenant before job, always, to avoid deadlock.
	tenantLock  = "hashtextextended($1,447119)"
	jobLock     = "hashtextextended($2,447120)"
	subjectLock = "hashtextextended($1,447121)"

	tenantHashSQL = "(SELECT sha256(erasure_salt || convert_to($1,'UTF8')) FROM queue_settings)"

	mainPoolSpare = 12
)

// Store is the queue's database handle. It is safe for concurrent use.
type Store struct {
	pool      *pgxpool.Pool
	heartbeat *pgxpool.Pool
	cfg       Config
	kinds     registry
	observer  Observer
	clock     clock.Clock
	// renewHook, when set, stands in for one heartbeat statement. A non-nil
	// error is returned instead of executing. Production leaves it nil. Tests
	// inject a transport failure without closing the pool.
	renewHook func(context.Context, lease) error
	// wake tells one idle dispatcher that work may be claimable now.
	wake chan struct{}
	// rescan tells the schedule watcher that a due time changed, so it must not sleep on.
	rescan chan struct{}
}

// Open validates the policy and the kind declarations, then connects two bounded pools: one
// for work and a small one reserved for lease renewals, so a saturated work pool can never
// starve the heartbeats that keep leases alive.
func Open(
	ctx context.Context, url string, cfg Config, kinds []Kind, observer Observer, c clock.Clock,
) (*Store, error) {
	if err := cfg.Validate(); err != nil {
		return nil, err
	}
	declared, err := newRegistry(cfg, kinds)
	if err != nil {
		return nil, err
	}
	if c == nil {
		return nil, fmt.Errorf("%w: a clock is required", ErrConfig)
	}
	main, err := pgxpool.ParseConfig(url)
	if err != nil {
		return nil, fmt.Errorf("parse database url: %w", err)
	}
	main.MaxConns = pg.Int32(cfg.Workers + mainPoolSpare + cfg.ExtraConns)
	main.BeforeConnect = cfg.BeforeConnect
	main.ConnConfig.RuntimeParams["statement_timeout"] = "15000"
	main.ConnConfig.RuntimeParams["lock_timeout"] = "12000"
	main.ConnConfig.RuntimeParams["default_transaction_isolation"] = "read committed"
	pool, err := pgxpool.NewWithConfig(ctx, main)
	if err != nil {
		return nil, fmt.Errorf("open pool: %w", err)
	}
	beat := main.Copy()
	beat.MaxConns = heartbeatMaxConns(cfg.Workers)
	// A beat starts one third of the way through the lease. Give it time to wait
	// for a concurrent Save, with a separate margin for the rest of the statement.
	// Keep the existing floors for short leases and bound waits on the shared pool
	// by the work pool's own timeout ceilings.
	lockTimeout := min(12000, max(1000, (cfg.Lease/2).Milliseconds()))
	statementTimeout := min(15000, max(2000, (cfg.Lease-cfg.Lease/3).Milliseconds()))
	beat.ConnConfig.RuntimeParams["lock_timeout"] = strconv.FormatInt(lockTimeout, 10)
	beat.ConnConfig.RuntimeParams["statement_timeout"] = strconv.FormatInt(statementTimeout, 10)
	heartbeat, err := pgxpool.NewWithConfig(ctx, beat)
	if err != nil {
		pool.Close()
		return nil, fmt.Errorf("open heartbeat pool: %w", err)
	}
	if observer == nil {
		observer = silent{}
	}
	store := &Store{
		pool: pool, heartbeat: heartbeat, cfg: cfg, kinds: declared, observer: observer,
		clock: c, wake: make(chan struct{}, 1), rescan: make(chan struct{}, 1),
	}
	if err := pool.Ping(ctx); err != nil {
		store.Close()
		return nil, fmt.Errorf("ping: %w", err)
	}
	return store, nil
}

// heartbeatMaxConns is one connection per running worker. A renew can wait on
// lock_timeout (up to 12s). A pool of 4 cannot renew jobd's 8 workers, or
// workerd's configured maximum of 64, inside one Lease/3 interval.
func heartbeatMaxConns(workers int) int32 {
	return pg.Int32(workers)
}

// Causes lists every cause this store accepts, for metrics that must report zeros.
func (s *Store) Causes() []Cause {
	out := make([]Cause, 0, len(s.kinds.causes))
	for c := range s.kinds.causes {
		out = append(out, c)
	}
	return out
}

// Config returns the policy the store was opened with.
func (s *Store) Config() Config { return s.cfg }

// Close releases both pools.
func (s *Store) Close() {
	s.pool.Close()
	s.heartbeat.Close()
}

// Ping checks the database is reachable.
func (s *Store) Ping(ctx context.Context) error {
	if err := s.pool.Ping(ctx); err != nil {
		return fmt.Errorf("ping: %w", err)
	}
	return nil
}

// columns is the one projection of a job row. scan reads exactly these, in this order.
const columns = `j.job_key,j.uid,j.kind,j.format,j.subject,j.meta,j.checkpoint,j.gated,j.initializing,
j.state,j.step,j.attempts,j.deterministic_attempts,j.reconcile_attempts,j.budget_allowed,j.budget_requeues,
j.lease_token,j.reason,j.outcome,j.created_at,j.updated_at,j.run_at,j.intent,j.intent_transient,
(j.order_key IS NOT NULL)`

// rawColumns is the same projection for a subquery or RETURNING list aliased q, keeping
// order_key so the outer query can derive Ordered from it.
const rawColumns = `q.job_key,q.uid,q.kind,q.format,q.subject,q.meta,q.checkpoint,q.gated,q.initializing,
q.state,q.step,q.attempts,q.deterministic_attempts,q.reconcile_attempts,q.budget_allowed,q.budget_requeues,
q.lease_token,q.reason,q.outcome,q.created_at,q.updated_at,q.run_at,q.intent,q.intent_transient,q.order_key`

func scan(row pgx.Row, extra ...any) (Job, error) {
	var j Job
	dest := append([]any{
		&j.Key, &j.Tenant, &j.Kind, &j.Format, &j.Subject, &j.Meta, &j.Checkpoint, &j.Gated, &j.Initializing,
		&j.State, &j.Step, &j.Attempts, &j.DeterministicAttempts, &j.ReconcileAttempts, &j.budgetAllowed,
		&j.BudgetRequeues, &j.Token, &j.Reason, &j.Outcome, &j.CreatedAt, &j.UpdatedAt, &j.RunAt, &j.intent,
		&j.intentTransient, &j.Ordered,
	}, extra...)
	err := row.Scan(dest...)
	if isNoRows(err) {
		return Job{}, ErrAbsent
	}
	if err != nil {
		return Job{}, fmt.Errorf("scan job: %w", err)
	}
	return j, nil
}

// Get returns the job with this key.
func (s *Store) Get(ctx context.Context, key string) (Job, error) {
	return scan(s.pool.QueryRow(ctx, "SELECT "+columns+" FROM queue_jobs j WHERE job_key=$1", key))
}

// Parked lists parked jobs, oldest first. An empty tenant lists every tenant.
func (s *Store) Parked(ctx context.Context, tenant string) ([]Job, error) {
	rows, err := s.pool.Query(ctx, "SELECT "+columns+
		" FROM queue_jobs j WHERE state='parked' AND ($1='' OR uid=$1) ORDER BY created_at,job_key", tenant)
	if err != nil {
		return nil, fmt.Errorf("list parked: %w", err)
	}
	jobs, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (Job, error) { return scan(row) })
	if err != nil {
		return nil, fmt.Errorf("list parked: %w", err)
	}
	return jobs, nil
}

// signal tells this replica's dispatchers that the schedule changed: one idle dispatcher
// wakes to claim, and the watcher recomputes when the next job is due. It never blocks.
func (s *Store) signal() {
	select {
	case s.wake <- struct{}{}:
	default:
	}
	select {
	case s.rescan <- struct{}{}:
	default:
	}
}

// schedule is what the watcher needs to choose its sleep.
type schedule struct {
	// next is the earliest future due time among jobs this replica can run; zero if none.
	next time.Time
	// overdue is true when such a job is already due and was not claimed.
	overdue bool
}

const nextDueSQL = `SELECT
 (SELECT ready_at FROM queue_jobs WHERE ready_at > statement_timestamp() AND kind=ANY($1) ORDER BY ready_at LIMIT 1),
 EXISTS(SELECT 1 FROM queue_jobs WHERE ready_at <= statement_timestamp() AND kind=ANY($1))`

// nextDue reads the schedule for the kinds this replica runs. Both halves are single index
// probes on queue_jobs_next_due.
func (s *Store) nextDue(ctx context.Context, can supported) (schedule, error) {
	var (
		next *time.Time
		out  schedule
	)
	err := s.pool.QueryRow(ctx, nextDueSQL, can.kinds).Scan(&next, &out.overdue)
	if err != nil {
		return schedule{}, fmt.Errorf("next due: %w", err)
	}
	if next != nil {
		out.next = *next
	}
	return out, nil
}

// Redrive returns a parked job to its schedule with its attempt counters reset. The
// lifetime budget-requeue count and the checkpoint are kept. A job parked while
// reconciling keeps its intent, so it resumes the reconciliation.
func (s *Store) Redrive(ctx context.Context, key string) error {
	j, err := s.Get(ctx, key)
	if err != nil {
		return err
	}
	return s.Tenant(ctx, j.Tenant, func(sc *Scope) error {
		return sc.Redrive(ctx, key, j.Token)
	})
}

// Redrive returns exactly the parked epoch of a job belonging to this tenant to
// its schedule. A newer terminal attempt cannot be reopened by an older command.
func (sc *Scope) Redrive(ctx context.Context, key string, expectedEpoch int64) error {
	tag, err := sc.conn.Exec(ctx, `UPDATE queue_jobs SET
state=CASE WHEN gated AND NOT initializing AND intent IS NULL THEN 'blocked' ELSE 'ready' END,
ready_at=clock_timestamp()+CASE WHEN gated AND NOT initializing AND intent IS NULL
  THEN $2*interval '1 microsecond' ELSE interval '0' END,
blocked_since=CASE WHEN gated AND NOT initializing AND intent IS NULL THEN clock_timestamp() END,
run_at=clock_timestamp(),attempts=0,deterministic_attempts=0,reconcile_attempts=0,
reason=NULL,outcome=NULL,updated_at=clock_timestamp()
WHERE job_key=$1 AND state='parked' AND uid=$3 AND lease_token=$4`, key, sc.store.cfg.GateTimeout.Microseconds(), sc.tenant, expectedEpoch)
	if err != nil {
		return fmt.Errorf("redrive: %w", err)
	}
	if tag.RowsAffected() == 0 {
		return ErrState
	}
	sc.store.signal()
	return nil
}

// CustomerWait counts custody held by funding, separately from owed work.
type CustomerWait struct {
	Owners, Units   int64
	AudioSeconds    float64
	ExpiredUnfunded int64
}

const customerWaitSQL = `SELECT count(distinct uid),count(*),coalesce(sum(audio_seconds),0),
(SELECT expired_unfunded FROM queue_settings)
FROM queue_jobs WHERE outcome IS NULL AND (custody_deadline IS NOT NULL OR timed_deadline IS NOT NULL)`

// WaitingOnCustomer reports current funding holds and the lifetime count expired.
func (s *Store) WaitingOnCustomer(ctx context.Context) (CustomerWait, error) {
	var w CustomerWait
	err := s.pool.QueryRow(ctx, customerWaitSQL).Scan(&w.Owners, &w.Units, &w.AudioSeconds, &w.ExpiredUnfunded)
	return w, err
}

// Stats counts eligible jobs and keeps customer wait outside backlog and oldest age.
type Stats struct {
	Counts            map[State]int64
	OldestSeconds     float64
	WaitingOnCustomer CustomerWait
}

// Stats computes both populations at the same database snapshot.
func (s *Store) Stats(ctx context.Context) (Stats, error) {
	// The summary row also exists for an empty queue, after the last owner is erased.
	rows, err := s.pool.Query(ctx, `WITH owed AS (
 SELECT state,count(*) AS jobs,COALESCE(max(extract(epoch FROM statement_timestamp()-coalesce(owed_since,created_at)))
      FILTER (WHERE outcome IS NULL),0)::float8 AS age
 FROM queue_jobs WHERE custody_deadline IS NULL AND timed_deadline IS NULL AND outcome IS DISTINCT FROM 'expired_unfunded' GROUP BY state)
 SELECT state,jobs,age,0,0,0::float8,0 FROM owed
 UNION ALL SELECT '',0,0,w.* FROM (`+customerWaitSQL+`) w`)
	if err != nil {
		return Stats{}, fmt.Errorf("stats: %w", err)
	}
	defer rows.Close()
	out := Stats{Counts: make(map[State]int64)}
	for rows.Next() {
		var state State
		var jobs int64
		var age float64
		var w CustomerWait
		if err := rows.Scan(&state, &jobs, &age, &w.Owners, &w.Units, &w.AudioSeconds, &w.ExpiredUnfunded); err != nil {
			return Stats{}, err
		}
		if state == "" {
			out.WaitingOnCustomer = w
			continue
		}
		out.Counts[state] = jobs
		out.OldestSeconds = max(out.OldestSeconds, age)
	}
	return out, rows.Err()
}

// Stranded reports due jobs whose kind or format this binary did not declare. During a
// rolling deployment a small number is normal on the old replicas. A number that stays above
// zero on every replica means jobs nobody runs. It returns the count and the seconds the
// oldest has been due.
//
// A replica that runs workers reports Workers.Stranded instead: it also counts declared
// kinds this replica has no handler for.
func (s *Store) Stranded(ctx context.Context) (int64, float64, error) {
	return s.stranded(ctx, s.kinds.pairs(s.kinds.names()))
}

const strandedSQL = `SELECT count(*),
COALESCE(max(extract(epoch FROM statement_timestamp()-ready_at)),0)::float8
FROM queue_jobs WHERE ready_at <= statement_timestamp() AND timed_deadline IS NULL
 AND (kind,format) NOT IN (SELECT k,f FROM unnest($1::text[],$2::int[]) AS s(k,f))`

func (s *Store) stranded(ctx context.Context, can supported) (int64, float64, error) {
	var (
		count  int64
		oldest float64
	)
	err := s.pool.QueryRow(ctx, strandedSQL,
		can.kinds, can.formats).Scan(&count, &oldest)
	if err != nil {
		return 0, 0, fmt.Errorf("stranded: %w", err)
	}
	return count, oldest, nil
}

// silent is the Observer used when the caller passes none.
type silent struct{}

func (silent) EntitlementReleased(time.Duration)  {}
func (silent) Outcome(string, Terminal, Cause)    {}
func (silent) Retry(string, Cause)                {}
func (silent) Yield(string, Cause)                {}
func (silent) BudgetRequeue(Cause)                {}
func (silent) Step(string, string, time.Duration) {}

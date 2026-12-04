package batchstore

import (
	"context"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const drainLimit = 64

// CommitResult adds the triggering unit's durable status to the K0 store result.
// RequestEntry is present whenever RequestCommitted is true.
type CommitResult struct {
	batch.CommitResult
	RequestCommitted bool
	RequestEntry     *rules.LogEntry
}

// Commit implements the K0 store contract until CommitResult gains the explicit
// request status. Its replay list includes the triggering unit at any sequence.
func (s *Store) Commit(ctx context.Context, g queue.Guarded, request batch.CommitRequest, decide batch.CommitRule) (batch.CommitResult, error) {
	result, err := s.CommitWithStatus(ctx, g, request, decide)
	if result.RequestCommitted && result.RequestEntry.Sequence <= result.Decision.Head.ProjectedSequence {
		result.PendingProjection = append(result.PendingProjection, *result.RequestEntry)
	}
	return result.CommitResult, err
}

// CommitWithStatus installs the immutable result, drains the ordered owner log
// and returns every outstanding projection receipt in the same transaction.
func (s *Store) CommitWithStatus(ctx context.Context, g queue.Guarded, request batch.CommitRequest, decide batch.CommitRule) (CommitResult, error) {
	if err := g.Err(); err != nil {
		return CommitResult{}, err
	}
	owner := ownerOf(request.Key)
	if err := validOwner(g.Tenant(), owner); err != nil {
		return CommitResult{}, err
	}
	if request.Key.SegmentID == "" || request.Receipt.Operation == "" || decide == nil {
		return CommitResult{}, ErrScope
	}
	job, err := batch.NewJob(batch.Job{Kind: batch.KindCommit, OwnerID: owner.ID, Epoch: owner.Epoch,
		SegmentID: request.Key.SegmentID, CommitReceipt: &request.Receipt})
	if err != nil || g.Operation(batch.StepCommit) != queue.OperationID(job.Key, batch.StepCommit) {
		return CommitResult{}, ErrScope
	}
	var result CommitResult
	err = s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		if fenceErr := checkCommitJob(ctx, tx, job, request); fenceErr != nil {
			return fenceErr
		}
		var commitErr error
		result, commitErr = commit(ctx, tx, owner, request, decide)
		return commitErr
	})
	if err != nil {
		return CommitResult{}, err
	}
	return result, nil
}

func checkCommitJob(ctx context.Context, tx pgx.Tx, expected queue.NewJob, request batch.CommitRequest) error {
	var job queue.Job
	err := tx.QueryRow(ctx, `SELECT uid,kind,subject,format,meta FROM queue_jobs
        WHERE uid=$1 AND job_key=$2 AND state='leased' AND lease_until > clock_timestamp() FOR UPDATE`,
		expected.Tenant, expected.Key).Scan(&job.Tenant, &job.Kind, &job.Subject, &job.Format, &job.Meta)
	if errors.Is(err, pgx.ErrNoRows) {
		return queue.ErrLease
	}
	if err != nil {
		return fmt.Errorf("check batch commit claim: %w", err)
	}
	decoded, err := batch.DecodeJob(job)
	if err != nil || decoded.Kind != batch.KindCommit || decoded.Epoch != request.Key.Epoch ||
		decoded.SegmentID != request.Key.SegmentID || !sameReceipt(*decoded.CommitReceipt, request.Receipt) {
		return ErrConflict
	}
	return nil
}

func commit(ctx context.Context, tx pgx.Tx, owner batch.Owner, request batch.CommitRequest, decide batch.CommitRule) (CommitResult, error) {
	if err := markResultReady(ctx, tx, request); err != nil {
		return CommitResult{}, err
	}
	head, err := readHead(ctx, tx, owner)
	if err != nil {
		return CommitResult{}, err
	}
	pending, err := pendingUnits(ctx, tx, owner)
	if err != nil {
		return CommitResult{}, err
	}
	now, err := databaseNow(ctx, tx)
	if err != nil {
		return CommitResult{}, err
	}
	if len(pending) > 0 && pending[0].HeadSince.IsZero() {
		pending[0].HeadSince = now
		if _, err = tx.Exec(ctx, `UPDATE batch_units SET head_since=$4
            WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3`, owner.ID, owner.Epoch, pending[0].Unit.Key.SegmentID, now); err != nil {
			return CommitResult{}, fmt.Errorf("stamp batch head: %w", err)
		}
	}
	exhausted := len(pending) > drainLimit
	input := rules.MergeInput{Head: head, Pending: pending[:min(len(pending), drainLimit)], Now: now,
		Policy: request.Policy, ScanExhausted: exhausted}
	decision := decide(input)
	if err = appendLog(ctx, tx, owner, input, decision); err != nil {
		return CommitResult{}, err
	}
	result := CommitResult{CommitResult: batch.CommitResult{Decision: decision}}
	err = loadCommitReplay(ctx, tx, request.Key, &result)
	return result, err
}

// A queue acknowledgement may have been lost after any prior append. Replay
// reads the whole outstanding tail, independently of the bounded drain size.
func loadCommitReplay(ctx context.Context, tx pgx.Tx, key batch.UnitKey, result *CommitResult) error {
	projected := result.Decision.Head.ProjectedSequence
	rows, err := tx.Query(ctx, `SELECT unit_id,capture_at_s,log_sequence,previous_unit,late_capture,committed_at,result
        FROM batch_units WHERE uid=$1 AND engine_epoch=$2 AND log_sequence IS NOT NULL
            AND (log_sequence>$4 OR unit_id=$3)
        ORDER BY log_sequence`, key.OwnerID, key.Epoch, key.SegmentID, projected)
	if err != nil {
		return fmt.Errorf("read committed batch entries: %w", err)
	}
	entry := rules.LogEntry{Unit: key}
	_, err = pgx.ForEachRow(rows, []any{&entry.Unit.SegmentID, &entry.Position.CaptureAt, &entry.Sequence,
		&entry.Previous, &entry.Late, &entry.CommitAt, &entry.Result}, func() error {
		entry.Position.SegmentID = entry.Unit.SegmentID
		if entry.Unit == key {
			requested := entry
			result.RequestCommitted, result.RequestEntry = true, &requested
		}
		if entry.Sequence > projected {
			result.PendingProjection = append(result.PendingProjection, entry)
		}
		entry = rules.LogEntry{Unit: key}
		return nil
	})
	return err
}

func readHead(ctx context.Context, tx pgx.Tx, owner batch.Owner) (rules.Head, error) {
	var head rules.Head
	var at *float64
	var id *string
	err := tx.QueryRow(ctx, `SELECT log_sequence,log_tail,watermark_at_s,watermark_unit,projected_sequence
        FROM batch_owners WHERE uid=$1 AND engine_epoch=$2`, owner.ID, owner.Epoch).
		Scan(&head.Sequence, &head.Tail, &at, &id, &head.ProjectedSequence)
	if err != nil {
		return rules.Head{}, fmt.Errorf("read batch head: %w", absent(err))
	}
	if at != nil {
		head.Watermark = &rules.Position{CaptureAt: *at, SegmentID: *id}
	}
	return head, nil
}

func markResultReady(ctx context.Context, tx pgx.Tx, request batch.CommitRequest) error {
	key := request.Key
	if err := unitWriteFence(ctx, tx, key); err != nil {
		return err
	}
	var state rules.UnitState
	var generation int64
	var prior *batch.ResultReceipt
	err := tx.QueryRow(ctx, `SELECT u.state,u.privacy_generation,u.result FROM batch_units u
        JOIN batch_owners o USING (uid,engine_epoch)
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3 AND u.privacy_generation >= o.erased_generation`,
		key.OwnerID, key.Epoch, key.SegmentID).Scan(&state, &generation, &prior)
	if err != nil {
		return fmt.Errorf("read batch commit unit: %w", absent(err))
	}
	switch state {
	case rules.ResultReady, rules.Committed:
		if prior == nil || !sameReceipt(*prior, request.Receipt) {
			return ErrConflict
		}
		return nil
	case rules.Pending:
	case rules.Binding, rules.Held, rules.Dead, rules.ExpiredUnfunded, rules.Fenced:
		return queue.ErrState
	}
	if _, err := tx.Exec(ctx, `UPDATE batch_units SET state='result_ready',result=$4,ready_at=clock_timestamp(),
        grant_token=NULL,compute_grant=NULL WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3 AND state='pending'`,
		key.OwnerID, key.Epoch, key.SegmentID, request.Receipt); err != nil {
		return fmt.Errorf("mark batch result ready: %w", err)
	}
	return insertArtifact(ctx, tx, key, generation, request.Receipt.Object, "result")
}

func pendingUnits(ctx context.Context, tx pgx.Tx, owner batch.Owner) ([]rules.MergeCandidate, error) {
	// Match the stable queue key across epochs. Keep all capture comparisons in
	// float8 and use the C-collated ID as the second half of the position.
	rows, err := tx.Query(ctx, `SELECT u.envelope,u.capture_at_s,
        CASE WHEN u.state<>'pending' THEN u.state
            WHEN q.outcome='failure' THEN 'dead'
            WHEN q.outcome='expired_unfunded' THEN 'expired_unfunded'
            WHEN q.outcome='fenced' THEN 'fenced'
            ELSE u.state END,u.result,u.ready_at,u.head_since,
        q.ready_at,q.lease_until,q.custody_deadline,
        COALESCE(q.intent IS NOT NULL AND q.outcome IS NULL,false),
        COALESCE(q.initializing AND q.state IN ('ready','blocked'),false),
        COALESCE((q.state='waiting' AND q.custody_deadline IS NOT NULL) OR q.timed_deadline IS NOT NULL,false)
        FROM batch_units u JOIN batch_owners o USING (uid,engine_epoch)
        LEFT JOIN queue_jobs q ON q.uid=u.uid AND q.job_key =
            (CASE WHEN u.envelope->>'Route'='provider' THEN 'bp:' ELSE 'bc:' END
            || octet_length(u.uid)::text || ':' || u.uid || ':' || u.engine_epoch::text || ':' || u.unit_id) COLLATE "C"
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.privacy_generation >= o.erased_generation
            AND u.state IN ('binding','pending','result_ready')
        ORDER BY u.capture_at_s,u.unit_id LIMIT $3`, owner.ID, owner.Epoch, drainLimit+1)
	if err != nil {
		return nil, fmt.Errorf("read pending batch units: %w", err)
	}
	pending, err := pgx.CollectRows(rows, scanCandidate)
	if err != nil {
		return nil, fmt.Errorf("scan pending batch units: %w", err)
	}
	return pending, nil
}

func scanCandidate(row pgx.CollectableRow) (rules.MergeCandidate, error) {
	var item rules.MergeCandidate
	var ready, headSince, available, lease, deadline pgtype.Timestamptz
	var capture float64
	err := row.Scan(&item.Unit, &capture, &item.State, &item.Result, &ready, &headSince, &available, &lease, &deadline,
		&item.RecoveryPending, &item.Promotable, &item.BacklogHeld)
	item.Unit.Position.CaptureAt = capture
	item.ReadyAt, item.HeadSince = ready.Time, headSince.Time
	item.AvailableAt, item.LeaseUntil, item.RecoveryDeadline = available.Time, lease.Time, deadline.Time
	return item, err
}

func appendLog(ctx context.Context, tx pgx.Tx, owner batch.Owner, input rules.MergeInput, decision rules.MergeDecision) error {
	candidates := make(map[batch.UnitKey]rules.MergeCandidate, len(input.Pending))
	for _, item := range input.Pending {
		candidates[item.Unit.Key] = item
	}
	head := input.Head
	for _, entry := range decision.Appends {
		if err := validateAppend(head, candidates[entry.Unit], entry); err != nil {
			return err
		}
		tag, err := tx.Exec(ctx, `UPDATE batch_units SET state='committed',log_sequence=$4,
            previous_unit=$5,late_capture=$6,committed_at=$7
            WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3 AND state='result_ready'`,
			owner.ID, owner.Epoch, entry.Unit.SegmentID, entry.Sequence, entry.Previous, entry.Late, input.Now)
		if err != nil {
			return fmt.Errorf("append batch log: %w", err)
		}
		if tag.RowsAffected() != 1 {
			return ErrConflict
		}
		delete(candidates, entry.Unit)
		head.Sequence, head.Tail = entry.Sequence, entry.Unit.SegmentID
		if !entry.Late {
			position := entry.Position
			head.Watermark = &position
		}
	}
	if !sameHead(head, decision.Head) {
		return ErrConflict
	}
	if len(decision.Appends) == 0 {
		return nil
	}
	at, id := watermark(head.Watermark)
	_, err := tx.Exec(ctx, `UPDATE batch_owners SET log_sequence=$3,log_tail=$4,watermark_at_s=$5,watermark_unit=$6
        WHERE uid=$1 AND engine_epoch=$2`, owner.ID, owner.Epoch, head.Sequence, head.Tail, at, id)
	return err
}

func sameHead(a, b rules.Head) bool {
	return a.Sequence == b.Sequence && a.Tail == b.Tail && a.ProjectedSequence == b.ProjectedSequence &&
		(a.Watermark == nil && b.Watermark == nil || a.Watermark != nil && b.Watermark != nil && *a.Watermark == *b.Watermark)
}

func validateAppend(head rules.Head, item rules.MergeCandidate, entry rules.LogEntry) error {
	if item.State != rules.ResultReady || item.Result == nil || entry.Position != item.Unit.Position ||
		entry.Sequence != head.Sequence+1 || entry.Previous != predecessor(head) || !sameReceipt(entry.Result, *item.Result) {
		return ErrConflict
	}
	late := head.Watermark != nil && (entry.Position.CaptureAt < head.Watermark.CaptureAt ||
		entry.Position.CaptureAt == head.Watermark.CaptureAt && entry.Position.SegmentID <= head.Watermark.SegmentID)
	if late != entry.Late {
		return ErrConflict
	}
	return nil
}

func predecessor(head rules.Head) string {
	if head.Tail == "" && head.Watermark != nil {
		return head.Watermark.SegmentID
	}
	return head.Tail
}

// ErrProjectionUnavailable marks the intentionally unwired post-commit boundary.
var ErrProjectionUnavailable = errors.New("batchstore: post-commit port unavailable")

// Projection is reserved for the post-commit lane.
func (s *Store) Projection(context.Context, queue.Guarded, batch.UnitKey) (batch.Unit, rules.ProjectionInput, error) {
	return batch.Unit{}, rules.ProjectionInput{}, ErrProjectionUnavailable
}

// SettleProjection is reserved for the post-commit lane.
func (s *Store) SettleProjection(context.Context, queue.Guarded, batch.UnitKey, int64, []batch.EffectReceipt, rules.ProjectionDecision) error {
	return ErrProjectionUnavailable
}

// Completion is reserved for the post-commit lane.
func (s *Store) Completion(context.Context, queue.Guarded, batch.Owner, string) (rules.CompletionInput, error) {
	return rules.CompletionInput{}, ErrProjectionUnavailable
}

// SettleCompletion is reserved for the post-commit lane.
func (s *Store) SettleCompletion(context.Context, queue.Guarded, batch.EffectReceipt) error {
	return ErrProjectionUnavailable
}

var _ batch.Store = (*Store)(nil)

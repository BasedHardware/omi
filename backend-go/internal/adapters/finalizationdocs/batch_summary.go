package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// SessionHandbackError returns the existing unpaid wake with its repair suffix.
type SessionHandbackError struct {
	Generation int64
	Due        time.Time
}

func (*SessionHandbackError) Error() string { return "batch session requires the original consumer" }

func (b batchSnapshot) handback(now time.Time) error {
	due := seconds(b.row, "due_at")
	if lease := seconds(b.row, "lease_until"); lease.After(due) {
		due = lease
	}
	if now.After(due) {
		due = now
	}
	return &SessionHandbackError{Generation: field[int64](b.row, "wake_generation"), Due: due}
}

func (b batchSnapshot) matches(w finalization.BatchWake) bool {
	return b.row["go_session_summary"] == w.Session && b.row["version"] == w.Version && b.row["task_token"] == w.Token
}

// BatchLease binds a producer wake, the live source and the single allowed
// paid request. No transcript or policy evidence is copied into the outbox.
type BatchLease struct {
	Delivery             SessionDelivery
	Wake                 finalization.BatchWake
	Operation, InputHash string
	SourceVersion        time.Time
	Generation, Revision int64
	Recover              bool
	RecoveredText        string
	snapshot             batchSnapshot
	claimedAt, expires   time.Time
}

type batchSnapshot struct {
	row, source, user document
	generation        int64
	version           time.Time
	outbox            docstore.Ref
}

func readBatchAuthority(tx *docstore.Tx, ref finalization.Ref, w finalization.BatchWake, now time.Time, admit bool) (batchSnapshot, error) {
	var b batchSnapshot
	var err error
	b.outbox, err = heldWakeRef(ref)
	if err != nil {
		return b, err
	}
	if _, err = tx.Get(b.outbox, &b.row); err != nil {
		return b, err
	}
	if b.row["document_id"] != fmt.Sprintf("%x", sha256.Sum256([]byte(ref.Owner+"\x00"+ref.ID))) || b.row["uid"] != ref.Owner || b.row["conversation_id"] != ref.ID || b.row["dormant"] != false || !ordinarySessionSummary(b.row) {
		return b, finalization.ErrStale
	}
	if err = b.preflight(w, now, admit); err != nil {
		return b, err
	}
	b.generation, b.user, err = notesAccount(tx, ref.Owner, now)
	if err != nil {
		return b, err
	}
	// A reserved GET cannot spend. Keep privacy, consent and BYOK in front
	// of it, but defer billing to the miss and the publication path.
	if !batchCloudAllowed(b.user) || !b.reserved(w) && !batchFunded(b.user, now) {
		return b, errPythonProfile
	}
	deleted, err := conversationTombstoned(tx, ref)
	if err != nil {
		return b, err
	}
	if deleted {
		return b, finalization.ErrStale
	}
	return b, nil
}

func readBatchSnapshot(tx *docstore.Tx, ref finalization.Ref, w finalization.BatchWake, now time.Time, admit bool) (batchSnapshot, error) {
	b, err := readBatchAuthority(tx, ref, w, now, admit)
	if err != nil {
		return b, err
	}
	if b.reserved(w) && !batchFunded(b.user, now) {
		return b, finalization.ErrSourceChanged
	}
	return b.loadSource(tx, ref)
}

func (b batchSnapshot) loadSource(tx *docstore.Tx, ref finalization.Ref) (batchSnapshot, error) {
	path, err := conversationRef(ref)
	if err != nil {
		return b, err
	}
	b.version, err = tx.GetVersion(path, &b.source)
	return b, err
}

func (b batchSnapshot) eligible(w finalization.BatchWake, now time.Time) bool {
	enabled, configured := b.user["private_cloud_sync_enabled"]
	return !b.version.IsZero() && (!configured || enabled == true) && b.sourceEligible(w, now)
}

func (b batchSnapshot) sourceEligible(w finalization.BatchWake, now time.Time) bool {
	r := b.source
	if r["has_photos"] == true || b.row["go_session_summary"] != w.Session || b.row["version"] != w.Version ||
		r["sync_batch_session_id"] != w.Session || r["sync_batch_session_revision"] != w.Revision || field[int64](r, "sync_content_revision") <= 0 {
		return false
	}
	if r["uid"] != nil && r["uid"] != b.row["uid"] || r["id"] != nil && r["id"] != b.row["conversation_id"] || b.row["summary_expected_revision"] != nil {
		return false
	}
	switch r["record_lane_owner"] {
	case "batch_live_v1":
		if r["private_cloud_sync_enabled"] != true {
			return false
		}
	case "batch_sync_v1":
	case nil:
		if b.row["conversation_id"] != w.Session {
			return false
		}
	default:
		return false
	}
	return batchFirstSummary(r, b.row, now)
}

func batchFirstSummary(r, row document, now time.Time) bool {
	debt := summaryDebt(r)
	if debt.LocalOnly || debt.Manual || debt.IntentionalShort || debt.HasSummary || debt.FinalizerOwns || r["uses_custom_stt"] != nil && r["uses_custom_stt"] != false || r["processing_deferred"] == true || r["capture_group"] != nil {
		return false
	}
	if !readableNotesSource(r) || r["has_content"] != true || r["sync_processing_hold"] != nil || r["smart_merge"] != nil || r["terminal_family"] != nil {
		return false
	}
	if r["status"] != "processing" && r["status"] != "completed" || r["finalization_engine"] != nil && r["finalization_engine"] != "python" || r[foldedCustodyField] != nil {
		return false
	}
	if row["summary_seen"] == true || debt.Historical || r["first_week_summary"] != nil || r["capture_time_trust"] == "untrusted" {
		return false
	}
	if r["summary_blocked_reason"] != nil || seconds(r, "summary_processing_lease_until").After(now) {
		return false
	}
	created := field[time.Time](r, "created_at")
	pending := seconds(row, "first_pending_at")
	return !created.IsZero() && !pending.IsZero() && now.Sub(created) < 72*time.Hour && now.Sub(pending) < 72*time.Hour
}

func (b batchSnapshot) admit(w finalization.BatchWake, jobID string, now time.Time, reserved bool, err error) error {
	if err != nil {
		if !reserved && errors.Is(err, errPythonProfile) && b.matches(w) {
			return b.handback(now)
		}
		if reserved && errors.Is(err, finalization.ErrStale) {
			return finalization.ErrSourceChanged
		}
		return err
	}

	if reserved {
		// A newer revision must never replace an unresolved paid key.
		// A repair may rotate task_token, but cannot transfer the lease.
		if b.row["go_batch_job"] != jobID || b.row["go_batch_lease"] != b.row["owner"] || field[string](b.row, "owner") == "" ||
			!field[time.Time](b.row, "go_batch_source_at").Equal(b.version) || b.row["go_batch_notes_generation"] != b.generation || !b.eligible(w, now) {
			return finalization.ErrSourceChanged
		}
		return nil
	}
	return b.admitUnpaid(w, now)
}

func (b batchSnapshot) admitUnpaid(w finalization.BatchWake, now time.Time) error {
	if !b.matches(w) ||
		b.source["sync_batch_session_id"] != w.Session || b.source["sync_batch_session_revision"] != w.Revision {
		return finalization.ErrStale
	}
	if b.row["owner"] != nil && b.row["owner"] != "" || seconds(b.row, "lease_until").After(now) {
		if b.row["go_batch_notes_key"] != nil && b.row["go_batch_version"] != w.Version {
			return b.handback(now)
		}
		return finalization.ErrStale
	}
	if !b.eligible(w, now) || seconds(b.row, "due_at").IsZero() || seconds(b.row, "due_at").After(now) {
		return b.handback(now)
	}
	return nil
}

func validBatchClaim(g queue.Guarded, claim finalization.Claim, w finalization.BatchWake) bool {
	in := claim.Intent
	return g.Tenant() == in.Ref.Owner && g.Operation(finalization.StepNotes) == queue.OperationID(in.JobID, finalization.StepNotes) &&
		claim.Epoch > 0 && in.Revision == w.Version && !claim.LiveBYOK && !in.RequiresBYOK
}

// BatchLookup recovers the exact reserved operation outside the claim.
type BatchLookup func(context.Context, queue.Guarded, string) (string, error)

// BatchResolve reads mutable preferences only for a potential new POST.
type BatchResolve func(context.Context, queue.Guarded, finalization.Ref) (string, error)

// BatchPrepare needs only the source and action validator on a recovery hit.
type BatchPrepare func(source, user map[string]any, owner string, recovered bool) (string, error)

// ClaimBatchSummary runs only local decoding and prompt construction in prepare.
// The claim and request digest commit together. A retry must recover that
// exact turn before resubmitting. A rotated, unclaimed wake stays with Python.
func (s Store) ClaimBatchSummary(ctx context.Context, g queue.Guarded, claim finalization.Claim, w finalization.BatchWake, admit bool, lookup BatchLookup, resolve BatchResolve, prepare BatchPrepare) (BatchLease, error) {
	in := claim.Intent
	if resolve == nil || prepare == nil || lookup == nil || !validBatchClaim(g, claim, w) {
		return BatchLease{}, finalization.ErrInvalid
	}
	evidence, evidenceErr := s.batchEvidence(ctx, g, in, w, admit)
	if evidenceErr != nil {
		return BatchLease{}, evidenceErr
	}
	owner, cached, resolveErr := evidence.resolveTurn(ctx, g, in, w, lookup, resolve, s.Clock.Now())
	if resolveErr != nil {
		return BatchLease{}, resolveErr
	}
	var lease BatchLease
	written, err := s.Docs.FencedCommitTime(ctx, g, in.Ref.Owner, func(tx *docstore.Tx) error {
		now := s.Clock.Now().UTC()
		b, err := readBatchSnapshot(tx, in.Ref, w, now, admit)
		reserved := b.reserved(w)
		if err = b.admit(w, in.JobID, now, reserved, err); err != nil {
			return err
		}
		if err = b.checkClaim(tx, in.Ref.Owner, w, evidence, now, cached != ""); err != nil {
			return err
		}
		input, err := prepare(b.source, b.user, owner, cached != "")
		if err != nil {
			if !reserved && (errors.Is(err, ErrUnsupported) || errors.Is(err, finalization.ErrInvalid)) {
				return b.handback(now)
			}
			return err
		}
		if cached != "" {
			input = field[string](evidence.row, "go_batch_notes_hash")
		}
		lease, err = b.claim(tx, in, w, input, now, reserved)
		return err
	})
	if err != nil {
		return BatchLease{}, err
	}
	lease.claimedAt, lease.RecoveredText = written, cached
	return lease, nil
}

func (b batchSnapshot) claim(tx *docstore.Tx, in finalization.Intent, w finalization.BatchWake, input string, now time.Time, reserved bool) (BatchLease, error) {
	rev := field[int64](b.source, "sync_content_revision")
	op := b.operation(in.Ref, w)
	l := BatchLease{snapshot: b, expires: now.Add(120 * time.Second), Wake: w, Revision: rev, Generation: b.generation, SourceVersion: b.version, Operation: op, InputHash: input}
	l.Recover = reserved
	if reserved && (b.row["go_batch_notes_key"] != op || b.row["go_batch_notes_hash"] != input) {
		return l, finalization.ErrSourceChanged
	}
	attempts := field[int64](b.row, "claim_attempts")
	if attempts < 0 || attempts == math.MaxInt64 || input == "" {
		return l, ErrUnsupported
	}
	token, err := newUUID()
	if err != nil {
		return l, err
	}
	owner := strings.ReplaceAll(token, "-", "")
	l.Delivery = SessionDelivery{Ref: in.Ref, SessionID: w.Session, LeaseToken: owner, Version: w.Version}
	return l, tx.Update(b.outbox, document{"owner": owner, "lease_until": unix(l.expires), "claim_attempts": attempts + 1,
		"go_batch_version": w.Version, "go_batch_lease": owner, "go_batch_job": in.JobID, "go_batch_notes_key": op, "go_batch_notes_hash": input, "go_batch_source_at": b.version, "go_batch_notes_generation": b.generation})
}

// CommitBatchSummary is the only publication point. Conflicts leave the
// current obligation untouched, including any replacement lease or revision.
func (s Store) CommitBatchSummary(ctx context.Context, g queue.Guarded, l BatchLease, e DeferredEffects, stage func(*docstore.Tx, map[string]any) error) (SessionWake, error) {
	d := l.Delivery
	var wake SessionWake
	err := s.Docs.Fenced(ctx, g, d.Ref.Owner, func(tx *docstore.Tx) error {
		now := s.Clock.Now().UTC()
		// Both source and lease use server update-time preconditions below.
		// A heartbeat, task repair, source edit or takeover aborts every write.
		b := l.snapshot
		if l.claimedAt.IsZero() || l.SourceVersion.IsZero() || !l.expires.After(now) || !b.eligible(l.Wake, now) {
			return finalization.ErrStale
		}
		if err := l.recheckAccount(tx, now); err != nil {
			return err
		}
		var err error
		e.EagerRevision = l.Revision
		wake, err = e.stage(tx, d.Ref, now)
		if err != nil {
			return err
		}
		if err = stage(tx, b.source); err != nil {
			return err
		}
		receipt := summaryReceipt(b.row, d, now)
		for _, k := range []string{"go_batch_version", "go_batch_lease", "go_batch_job", "go_batch_notes_key", "go_batch_notes_hash", "go_batch_notes_generation", "go_batch_source_at"} {
			receipt[k] = docstore.DeleteField
		}
		return tx.UpdateAtVersion(b.outbox, receipt, l.claimedAt)
	})
	if err != nil {
		if errors.Is(err, finalization.ErrStale) {
			return SessionWake{}, finalization.ErrSourceChanged
		}
		var failed *docstore.CallError
		if errors.Is(err, docstore.ErrMissing) || errors.As(err, &failed) && failed.Code == "FailedPrecondition" {
			return SessionWake{}, finalization.ErrSourceChanged
		}
		return SessionWake{}, err
	}
	return wake, nil
}

func (l BatchLease) recheckAccount(tx *docstore.Tx, now time.Time) error {
	d := l.Delivery
	generation, user, err := notesAccount(tx, d.Ref.Owner, now)
	if errors.Is(err, finalization.ErrStale) {
		return finalization.ErrSourceChanged
	}
	if err != nil {
		return err
	}
	if generation != l.Generation || !batchFunded(user, now) || user["language"] != l.snapshot.user["language"] || user["time_zone"] != l.snapshot.user["time_zone"] {
		return finalization.ErrSourceChanged
	}
	deleted, err := conversationTombstoned(tx, d.Ref)
	if err != nil {
		return err
	}
	if deleted {
		return finalization.ErrSourceChanged
	}
	return nil
}

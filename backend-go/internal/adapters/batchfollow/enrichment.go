package batchfollow

import (
	"context"
	"errors"
	"math"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const outboxCollection = "sync_reprocess_outbox"

// Dispatch is the Python outbox's durable queue and OIDC routing binding.
type Dispatch struct {
	Queue     string
	Handler   string
	Audience  string
	InvokerSA string
}

func (d Dispatch) valid() bool {
	for _, v := range []string{d.Queue, d.Handler, d.Audience, d.InvokerSA} {
		if v == "" || strings.TrimSpace(v) != v {
			return false
		}
	}
	u, err := url.Parse(d.Handler)
	return err == nil && u.Scheme == "https" && u.Host != "" && u.RawQuery == "" && u.Fragment == "" &&
		(strings.HasSuffix(u.Path, "/v2/sync-jobs/run") || strings.HasSuffix(u.Path, "/v2/enrichment/run")) && d.Audience == d.Handler
}

func (d Dispatch) fields() document {
	return document{"queue": d.Queue, "handler": d.Handler, "audience": d.Audience, "invoker_sa": d.InvokerSA}
}

func dispatchOf(row document) Dispatch {
	d := field[document](row, "dispatch")
	return Dispatch{field[string](d, "queue"), field[string](d, "handler"), field[string](d, "audience"), field[string](d, "invoker_sa")}
}

// EnrichmentPolicy is the dispatch and summary policy frozen by the runtime.
// An unbound default queue leaves a pullable Python obligation.
type EnrichmentPolicy struct {
	Default              Dispatch
	Backfill             Dispatch
	BackfillRouting      bool
	Settle               time.Duration
	FirstSummary         document
	FirstSummaryDeadline time.Duration
	DemandProcessing     bool
}

// EnrichmentTask is the Python consumer's named wake, with no paid work in Go.
type EnrichmentTask struct {
	Dispatch Dispatch
	Name     string
	RowID    string
	Token    string
	DueAt    time.Time
}

type readyReceipt struct {
	Operation string            `firestore:"operation"`
	Outputs   []string          `firestore:"outputs"`
	Wakes     map[string]string `firestore:"wakes"`
	Ready     bool              `firestore:"ready"`
}

func followupKey(id batch.EffectID) string {
	return digest(strconv.FormatInt(id.Authority.Owner.Epoch, 10) + "\x00" + id.SegmentID + "\x00" + id.PartID)
}

func readLedger(tx *docstore.Tx, ref docstore.Ref) (document, error) {
	var row document
	found, err := tx.Get(ref, &row)
	if err == nil && !found {
		return nil, batch.ErrFollowupGone
	}
	return row, err
}

func lookupReady(row document, id batch.EffectID) document {
	return field[document](field[document](field[document](row, "batch_go"), "followups"), followupKey(id))
}

// ReadReady exposes the durable readiness and canonical output order to the
// completion adapter. The assignment receipt is a separate fact.
func (s Store) ReadReady(ctx context.Context, g queue.Guarded, part batch.FollowupPart) ([]string, bool, error) {
	uid := g.Tenant()
	ledger, err := s.ledger(part)
	if err != nil {
		return nil, false, err
	}
	var outputs []string
	var ready bool
	err = s.fenced(ctx, g, part, func(tx *docstore.Tx) error {
		row, err := readLedger(tx, ledger)
		if err != nil {
			return err
		}
		receipt := lookupReady(row, part.ID)
		ready = receipt["ready"] == true
		outputs = nil
		for _, v := range field[[]any](receipt, "outputs") {
			cid, ok := v.(string)
			if !ok {
				return batch.ErrProjectionInvariant
			}
			cid, _, err := resolve(tx, uid, cid, true)
			if err != nil {
				return err
			}
			if !slices.Contains(outputs, cid) {
				outputs = append(outputs, cid)
			}
		}
		return nil
	})
	return outputs, ready, err
}

// Arm commits the outbox mutations and exactly one ready receipt together.
// A retry finds the part's receipt even if the Python worker drained its row.
func (s Store) Arm(ctx context.Context, g queue.Guarded, part batch.FollowupPart, op string) error {
	if op == "" || part.ID.SegmentID == "" || part.ID.PartID == "" {
		return batch.ErrInvalidJob
	}
	ledger, err := s.ledger(part)
	if err != nil {
		return err
	}
	now := epochSeconds(s.Clock.Now())
	return s.fenced(ctx, g, part, func(tx *docstore.Tx) error {
		row, err := readLedger(tx, ledger)
		if err != nil {
			return err
		}
		if previous := lookupReady(row, part.ID); previous["ready"] == true {
			if previous["operation"] != op {
				return batch.ErrProjectionConflict
			}
			return nil
		}
		receipt, writes, err := s.planArm(tx, part, op, now)
		if err != nil {
			return err
		}
		for ref, patch := range writes {
			if err := tx.Set(ref, patch); err != nil {
				return err
			}
		}
		return tx.Update(ledger, document{"batch_go.followups." + followupKey(part.ID): receipt})
	})
}

func (s Store) planArm(tx *docstore.Tx, part batch.FollowupPart, op string, now float64) (readyReceipt, map[docstore.Ref]document, error) {
	uid := part.ID.Authority.Owner.ID
	receipt := readyReceipt{Operation: op, Ready: true, Wakes: make(map[string]string)}
	writes := make(map[docstore.Ref]document)
	seen := make(map[string]bool)
	for _, from := range part.Outputs {
		cid, _, err := resolve(tx, uid, from, true)
		if err != nil {
			return readyReceipt{}, nil, err
		}
		if !seen[cid] {
			receipt.Outputs = append(receipt.Outputs, cid)
			seen[cid] = true
		}
		if !part.NeedsEnrichment(from) {
			continue
		}
		rowID := digest(uid + "\x00" + cid)
		ref, err := docstore.Doc(outboxCollection, rowID)
		if err != nil {
			return readyReceipt{}, nil, err
		}
		if _, already := writes[ref]; already {
			continue
		}
		var row document
		if _, err := tx.Get(ref, &row); err != nil {
			return readyReceipt{}, nil, err
		}
		token := digest(op + "\x00" + rowID)[:32]
		patch, wake, err := s.Policy.updateOutbox(row, part, from, cid, rowID, token, now)
		if err != nil {
			return readyReceipt{}, nil, err
		}
		writes[ref] = patch
		if wake {
			receipt.Wakes[rowID] = token
		}
	}
	return receipt, writes, nil
}

// Wake rechecks the receipt, redirections and current tokens before delivering
// named tasks. A later task version, dormancy or deletion suppresses an old wake.
func (s Store) Wake(ctx context.Context, g queue.Guarded, part batch.FollowupPart, op string) error {
	uid := g.Tenant()
	ledger, err := s.ledger(part)
	if err != nil {
		return err
	}
	var tasks []EnrichmentTask
	err = s.fenced(ctx, g, part, func(tx *docstore.Tx) error {
		row, err := readLedger(tx, ledger)
		if err != nil {
			return err
		}
		receipt := lookupReady(row, part.ID)
		if receipt["ready"] != true || receipt["operation"] != op {
			return batch.ErrProjectionInvariant
		}
		tasks, err = pendingTasks(tx, uid, field[document](receipt, "wakes"))
		return err
	})
	if err != nil {
		return err
	}
	for _, task := range tasks {
		if s.Tasks == nil {
			return ErrConfiguration
		}
		if err := s.Tasks.WakeEnrichment(ctx, g, task); err != nil {
			return err
		}
	}
	return nil
}

func pendingTasks(tx *docstore.Tx, uid string, wakes document) ([]EnrichmentTask, error) {
	tasks := make([]EnrichmentTask, 0, len(wakes))
	for rowID, token := range wakes {
		row, err := get(tx, outboxCollection, rowID)
		if err != nil {
			return nil, err
		}
		if row["uid"] != uid || row["dormant"] == true || row["task_token"] != token {
			continue
		}
		cid := field[string](row, "conversation_id")
		canonical, _, err := resolve(tx, uid, cid, true)
		if errors.Is(err, batch.ErrFollowupGone) || err == nil && canonical != cid {
			continue
		}
		if err != nil {
			return nil, err
		}
		d := dispatchOf(row)
		if d.valid() {
			token := field[string](row, "task_token")
			tasks = append(tasks, EnrichmentTask{d, "sr-" + rowID + "-" + token, rowID, token, time.Unix(int64(math.Ceil(number(row["due_at"]))), 0).UTC()})
		}
	}
	return tasks, nil
}

package conversationviews

import (
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Python's admission read bounds (utils/conversations/transcribing_hold.py:40-42).
const (
	admissionPerQuery = 30
	admissionMaxReads = 256
	admissionBudget   = 1500 * time.Millisecond
	// minRPC is LIST_READ_MIN_RPC_SECONDS: no read starts this close to the read deadline.
	minRPC = 50 * time.Millisecond
)

// listAdmissions is transcribing_hold.read_admissions(uid, rows, budget=budget) on the list
// (routers/conversations.py:1664): the owner's batch jobs for the page's pending rows, 30
// conversations a query, at most 256 job reads and never past the page budget, each query
// billed max(1, jobs) and charged to the budget. A query that outlasts Python's per-query
// timeout (the rest of the 1.5 s admission budget, or of the page) ends the read with no state
// for its batch, as Python's DeadlineExceeded does. A spent budget or deadline ends the read and
// marks the page truncated, as ListReadBudget.check does. A failed or undecodable read, and a
// window back to the epoch, refuse: Python degrades, which Go cannot prove.
func (s *Store) listAdmissions(tx docstore.TenantReadTx, rows []readmodel.Row, b *readmodel.Budget, truncated *bool, now time.Time) (map[string]readmodel.Admission, error) {
	l := s.list
	ids, err := pendingIDs(rows, now, l.cfg.Home)
	if err != nil || len(ids) == 0 || (s.batchStage != "prod" && s.batchStage != "dev") {
		return nil, err
	}
	window := maxAgeSeconds(l.cfg.Home)
	if window >= float64(now.Unix()) {
		return nil, refuse(reasonAdmissionUnread)
	}
	started, remaining := l.clk.Now(), admissionMaxReads
	states := map[string]readmodel.Admission{}
	for batch := range slices.Chunk(ids, admissionPerQuery) {
		asked := l.clk.Now()
		limit := min(remaining, max(0, b.MaxDocuments-b.Charged))
		// timeout = min(budget.rpc_timeout(), admission deadline - now)
		timeout := min(admissionBudget-asked.Sub(started), b.ReadDeadline.Sub(asked))
		if limit <= 0 || asked.Sub(started) >= admissionBudget {
			break
		}
		if b.ReadDeadline.Sub(asked) <= minRPC {
			*truncated = true // rpc_timeout marks the budget exhausted
			break
		}
		jobs, err := tx.BatchAdmissionJobs(s.batchStage, batch, limit)
		if l.clk.Now().Sub(asked) >= timeout {
			// Python's query raises DeadlineExceeded at this timeout and read_admissions degrades:
			// this batch and every later one set no state and charge nothing. A transaction read
			// takes no per-call deadline, so Go waits for the answer and discards it.
			break
		}
		if err != nil {
			return nil, refuse(reasonAdmissionUnread)
		}
		reads := max(1, len(jobs))
		remaining -= reads
		b.Charged += reads
		if *truncated || b.Charged > b.MaxDocuments || !l.clk.Now().Before(b.ReadDeadline) {
			*truncated = true // budget.charge's check raises: this batch sets no state
			break
		}
		if len(jobs) == limit {
			break // a truncated chunk cannot establish that all matching siblings were considered
		}
		batchStates(states, batch, jobs, now, window)
	}
	return states, nil
}

// batchStates is _admission over each conversation's jobs in one query's batch.
func batchStates(states map[string]readmodel.Admission, batch []string, jobs []docstore.BatchAdmission, now time.Time, window float64) {
	byID := map[string][]docstore.BatchAdmission{}
	for _, job := range jobs {
		byID[job.Conversation] = append(byID[job.Conversation], job)
	}
	for _, id := range batch {
		if state := admission(byID[id], now, window); state != "" {
			states[id] = readmodel.Admission(state)
		}
	}
}

// pendingIDs is read_admissions' ids: each row's id, once, in page order, where
// _pending_admission holds. homeproject applies an admission exactly to a pending row (the
// empty-capture hold, its one earlier return, needs an in-progress row; pending needs a
// completed one), and every admission branch writes transcription_admission, so a row is
// pending when each probe admission comes back as itself.
func pendingIDs(rows []readmodel.Row, now time.Time, cfg readmodel.HomeConfig) ([]string, error) {
	var ids []string
	seen := map[string]bool{}
	for _, row := range rows {
		id, ok := row["id"].(string)
		if !ok || id == "" || seen[id] {
			continue
		}
		pending := true
		for _, state := range []readmodel.Admission{"processing", "allowance_held"} {
			held, err := homeproject.DetailHold(row, &state, now, cfg)
			if err != nil {
				return nil, err
			}
			pending = pending && held["transcription_admission"] == string(state)
		}
		if pending {
			seen[id] = true
			ids = append(ids, id)
		}
	}
	return ids, nil
}

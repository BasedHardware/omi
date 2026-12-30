package stagedtaskstore

import (
	"context"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type itemInvalidator interface {
	Begin(context.Context, string) func(context.Context, bool)
}

// Promoter coordinates Candidate and action-item commits with their cache fences.
type Promoter struct {
	*ResolutionStore
	Items  itemInvalidator
	Sender interface {
		Reminder(ctx context.Context, uid, taskID, description, due string) error
	}
	EmptyTTL          time.Duration
	RemindersDisabled bool
}

// ReminderPolicyDisabled mirrors config.explicit_reminders.enabled, including an unset flag.
func ReminderPolicyDisabled(value string, set bool) bool {
	return set && !oneOf(strings.ToLower(strings.TrimSpace(value)), "1", "true", "yes", "on")
}

// PromotionTTL preserves the separate short and long negative-cache namespaces.
func PromotionTTL(enabled, long string) time.Duration {
	if strings.EqualFold(strings.TrimSpace(enabled), "false") {
		return 0
	}
	if strings.EqualFold(strings.TrimSpace(long), "false") {
		return 90 * time.Second
	}
	return time.Hour
}

const readVersion = `
if redis.call('EXISTS', KEYS[2]) == 1 then return '!busy' end
local v = redis.call('GET', KEYS[1])
if v then return v end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return ARGV[1]
`

func (p Promoter) empty(ctx context.Context, uid string, gen int64) (bool, func()) {
	if p.EmptyTTL == 0 {
		return false, nil
	}
	key := promoteVersionKey(uid)
	reply, err := p.redis.Do(ctx, "EVAL", readVersion, "2", key, key+":writers", versionToken(), candidateVersionTTL)
	if err != nil || reply.Str == "!busy" || reply.Str == "" {
		return false, nil
	}
	marker := key + ":" + strconv.FormatInt(gen, 10) + ":" + reply.Str
	if p.EmptyTTL == time.Hour {
		marker += ":hour"
	}
	current := func() bool {
		v, _, readErr := p.redis.Get(ctx, key)
		return readErr == nil && v == reply.Str
	}
	hit, _, err := p.redis.Get(ctx, marker)
	if err != nil {
		return false, nil
	}
	if hit == "1" && current() {
		return true, nil
	}
	// Redis PXAT uses wall time, independently of the domain clock.
	due := clock.System{}.Now().Add(p.EmptyTTL).UnixMilli()
	return false, func() {
		if current() {
			if _, writeErr := p.redis.Do(ctx, "SET", marker, "1", "PXAT", strconv.FormatInt(due, 10)); writeErr != nil {
				return
			}
		}
	}
}

func failure(status int, detail string) error {
	return &apix.Error{Status: status, Reason: "promotion_failed", Detail: detail}
}

// Promote selects one visible row, commits the decision and then retires its sources.
func (p Promoter) Promote(ctx context.Context, c apix.Call) (stagedtasks.Document, error) {
	var gen int64
	var id string
	var candidate, legacy document
	var fill func()
	uid := c.Tenant()
	err := New(p.docs).read(ctx, c, func(tx docstore.TenantReadTx, current int64) error {
		gen = current
		var hit bool
		hit, fill = p.empty(ctx, uid, current)
		if hit {
			return stagedtasks.ErrNoTask
		}
		var rows, candidates []stagedtasks.Document
		if e := projectionRows(tx, gen, &rows, &candidates, 0); e != nil {
			return e
		}
		var visibilityErr error
		id, visibilityErr = firstVisible(tx, rows, candidates)
		if visibilityErr != nil || id == "" {
			return visibilityErr
		}
		// Resolve the public ID by path in the same snapshot as the ranking.
		var raw document
		if _, e := tx.Get([]string{"candidates", id}, &raw); e != nil {
			return e
		}
		candidate = candidateDocument(raw, gen)
		legacy = nil
		for _, row := range rows {
			if row["id"] == id {
				legacy = row
				break
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	if id == "" {
		if fill != nil {
			fill()
		}
		return nil, stagedtasks.ErrNoTask
	}
	return p.promoteSelected(ctx, c, gen, id, candidate, legacy)
}

// Only the first visible row is promoted. Check its sources first, then work
// through bounded batches if deleted rows lead the ranking. Keep the same
// snapshot and legacy evidence rules as the list.
func firstVisible(tx docstore.TenantReadTx, rows, candidates []stagedtasks.Document) (string, error) {
	legacy := legacySources{}
	for _, row := range rows {
		legacy[stringField(row, "id")] = stringField(row, "conversation_id")
	}
	pending := map[string]stagedtasks.Document{}
	for _, row := range candidates {
		if row["status"] == "pending" && stagedtasks.Compatible(row) {
			pending[stringField(row, "candidate_id")] = row
		}
	}
	return legacy.firstVisibleID(tx, stagedtasks.PromotionOrder(rows, candidates), pending)
}

func (legacy legacySources) firstVisibleID(tx docstore.TenantReadTx, order []string, pending map[string]stagedtasks.Document) (string, error) {
	for size := 1; len(order) > 0; size = 100 {
		batch := order[:min(size, len(order))]
		order = order[len(batch):]
		var ids []string
		for _, id := range batch {
			if row := pending[id]; row != nil {
				ids = append(ids, legacy.conversations(row)...)
			} else {
				ids = append(ids, legacy[id])
			}
		}
		deleted, err := tx.DeletedConversations(ids)
		if err != nil {
			return "", err
		}
		for _, id := range batch {
			gone := deleted[legacy[id]]
			if row := pending[id]; row != nil {
				gone = legacy.gone(row, deleted)
			}
			if !gone {
				return id, nil
			}
		}
	}
	return "", nil
}

func (p Promoter) promoteSelected(ctx context.Context, c apix.Call, gen int64, id string, candidate, legacy document) (stagedtasks.Document, error) {
	var err error
	historical := !stagedtasks.Compatible(candidate)
	if historical {
		if legacy == nil || pyvalue.Truthy(legacy["completed"]) {
			return nil, failure(404, "Staged task not found or already promoted")
		}
		candidate, err = p.createRow(ctx, c, gen, id, legacy)
		if err != nil {
			return nil, err
		}
	}
	if candidate["status"] != "accepted" && candidate["status"] != "pending" {
		return nil, failure(404, "Staged task not found or already closed")
	}
	taskID, err := p.accept(ctx, c, gen, candidate)
	if err != nil {
		return nil, err
	}
	ctx, cancel := pg.Cleanup(ctx, 10*time.Second)
	defer cancel()
	c = apix.AccountingCall(ctx, c)
	task, err := p.readPromoted(ctx, c, taskID, stringField(candidate, "candidate_id"))
	if err != nil {
		return nil, err
	}
	if rules.Fields(task).Locked() {
		return nil, failure(402, "A paid plan is required to access this action item.")
	}
	ids := stagedtasks.LegacyIDs(candidate)
	if historical {
		ids = []string{id}
	}
	return task, p.retire(ctx, c, ids...)
}

func (p Promoter) retire(ctx context.Context, c apix.Call, ids ...string) error {
	if len(ids) == 0 {
		return nil
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	uid := c.Tenant()
	defer p.beginCandidateWrite(ctx, uid)()
	return p.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		for _, id := range ids {
			ref, err := docstore.Doc("users", uid, "staged_tasks", id)
			if err != nil {
				return err
			}
			if err = tx.Delete(ref); err != nil {
				return err
			}
		}
		return nil
	})
}

// A committed decision owns both effects until the handler returns. Rebind
// the call as well as the context so docstore keeps the shutdown fence but
// ignores a disconnect. Local failure must not spend the reminder's budget.
func (p Promoter) afterDecision(ctx context.Context, c apix.Call, gen int64, id, taskID string, create bool) error {
	var localErr error
	if create {
		local, cancel := pg.Cleanup(ctx, 10*time.Second)
		localErr = p.finishLocal(local, apix.AccountingCall(local, c), gen, id)
		cancel()
	}
	if p.Sender == nil || taskID == "" {
		return localErr
	}
	push, cancel := pg.Cleanup(ctx, 30*time.Second)
	defer cancel()
	task, err := p.takeReminder(push, apix.AccountingCall(push, c), gen, id, taskID)
	if err == nil && task != nil && !rules.Fields(task).Hidden() && !rules.Fields(task).Deleted() {
		err = p.sendReminder(push, c, taskID, task)
	}
	if localErr != nil {
		return localErr
	}
	return err
}

// CandidateRecord forbids extra fields. Python reads resolution claims as
// dictionaries and ignores this field. Merge preserves a legacy lease.
const pendingReminder = "pending_reminder"

func (w *promotionWrite) markReminder(id, taskID, attempt string) error {
	ref, err := docstore.Doc("users", w.uid, "candidate_resolution_claims", id)
	if err != nil {
		return err
	}
	return w.tx.Merge(ref, document{pendingReminder: document{"generation": w.gen, "task_id": taskID, "attempt": attempt}})
}

// Only the nonce written by this invocation proves an ambiguous commit.
func (p Promoter) committedReminder(ctx context.Context, c apix.Call, gen int64, id, attempt string) bool {
	check, cancel := pg.Cleanup(ctx, 5*time.Second)
	defer cancel()
	var claim document
	err := p.docs.ReadTenant(check, apix.AccountingCall(check, c), func(tx docstore.TenantReadTx) error {
		claim = nil
		_, err := tx.Get([]string{"candidate_resolution_claims", id}, &claim)
		return err
	})
	pending := object(claim[pendingReminder])
	return err == nil && pending["generation"] == gen && pending["attempt"] == attempt
}

// A replay and the original caller compete for the same pending attempt.
// Consume it together with reading the current task, before contacting FCM.
func (p Promoter) takeReminder(ctx context.Context, c apix.Call, gen int64, id, taskID string) (document, error) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "candidate_resolution_claims", id)
	if err != nil {
		return nil, err
	}
	var task document
	err = p.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		task = nil
		var claim document
		if _, e := tx.Get(ref, &claim); e != nil {
			return e
		}
		pending := object(claim[pendingReminder])
		if pending["generation"] != gen || pending["task_id"] != taskID || stringField(pending, "attempt") == "" {
			return nil
		}
		w := promotionWrite{uid: uid, tx: tx}
		var e error
		task, e = w.get("action_items", taskID)
		if e != nil {
			return e
		}
		if len(claim) == 1 {
			return tx.Delete(ref)
		}
		return tx.Update(ref, document{pendingReminder: docstore.DeleteField})
	})
	return task, err
}

func (p Promoter) sendReminder(ctx context.Context, c apix.Call, id string, task document) error {
	if pyvalue.Truthy(task["reminder_origin"]) && (p.RemindersDisabled || oneOf(object(task["due"])["kind"], "date", "none", "unresolved")) {
		return nil
	}
	due := ""
	if !pyvalue.Truthy(task["completed"]) && (task["status"] == nil || task["status"] == "active") {
		switch at := task["due_at"].(type) {
		case time.Time:
			due = iso(at)
		case string:
			due = legacyDeadline(at)
		}
	}
	return p.Sender.Reminder(ctx, c.Tenant(), id, stringField(task, "description"), due)
}

// prepare_action_item_for_read converts legacy ISO strings to UTC and
// drops malformed timestamps before deciding whether to cancel the alarm.
func legacyDeadline(value string) string {
	value = strings.Replace(value, " ", "T", 1)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z0700", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if t, err := time.Parse(layout, value); err == nil {
			return iso(t.Truncate(time.Microsecond))
		}
	}
	return ""
}

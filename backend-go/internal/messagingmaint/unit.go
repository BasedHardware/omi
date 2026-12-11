// Package messagingmaint is the messaging retention cleanup as a job kind.
//
// Once per tick it removes four classes of content-free rows the messaging channels leave
// behind: expired link proofs, identities of unknown senders that have been silent past the
// retention, completed inbox rows past the retention, and expired waitlist entries. It
// replaces MessagingStore.cleanup (backend/database/messaging.py) and its entry point
// (backend/utils/messaging/maintenance.py).
//
//   - unit.go holds the kind's declaration, the tick, the receipt and the pure decisions.
//   - ports.go declares the one port, Store.
//   - service.go is admission and the queue handler.
//   - rules decides what may be deleted.
package messagingmaint

import (
	"encoding/json"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// Kind is the queue kind name.
	Kind = "messaging_cleanup"
	// Format is the version of the job's stored input and checkpoint.
	Format = 1
	// Tenant owns the kind's jobs. The cleanup works across accounts, so its jobs belong to
	// no account: every write for an account is fenced on that account in the store.
	Tenant = "system:messaging-maintenance"
)

// Pass is one of the four sweeps. A job's step is the pass it will run next.
type Pass string

// The passes, in the order they run.
const (
	PassProofs     Pass = "proofs"
	PassIdentities Pass = "identities"
	PassInbox      Pass = "inbox"
	PassWaitlist   Pass = "waitlist"
)

// StepSwept is the step of a job that finished every pass.
const StepSwept = "swept"

// Passes lists every pass in run order.
func Passes() []Pass { return []Pass{PassProofs, PassIdentities, PassInbox, PassWaitlist} }

// The causes this kind returns on its own. A store adapter's causes are declared with it.
const (
	// CauseInputUnreadable means the job's stored input or step could not be read. It cannot
	// happen for a job this package admitted; it parks a corrupted row instead of looping.
	CauseInputUnreadable queue.Cause = "messaging_cleanup_input_unreadable"
	// CauseStepFailed is recorded when a pass fails with an error no adapter classified.
	CauseStepFailed queue.Cause = "messaging_cleanup_step_failed"
)

// Declaration is the kind's entry in the queue's registry. adapterCauses are the causes the
// Store adapter can return; the binary supplies them when it wires the kind.
func Declaration(adapterCauses ...queue.Cause) queue.Kind {
	steps := []string{StepSwept}
	for _, pass := range Passes() {
		steps = append(steps, string(pass))
	}
	return queue.Kind{
		Name: Kind, Formats: []int{Format}, Steps: steps,
		Causes: slices.Concat([]queue.Cause{CauseInputUnreadable, CauseStepFailed}, adapterCauses),
	}
}

// ErrInvalid means a service, a job or a checkpoint of this kind is not usable.
var ErrInvalid = errors.New("messagingmaint: invalid cleanup job or configuration")

// Tick identifies one scheduled run: the hour it belongs to. Two runs started in the same
// hour are the same job, so a platform retry resumes the first run instead of adding one.
type Tick struct{ hour time.Time }

// TickAt returns the tick that contains now.
func TickAt(now time.Time) Tick { return Tick{hour: now.UTC().Truncate(time.Hour)} }

const tickLayout = "2006-01-02T15Z"

// String is the tick's name in job keys and subjects, for example 2026-12-10T21Z.
func (t Tick) String() string { return t.hour.Format(tickLayout) }

// Key is the job key of a tick.
func Key(t Tick) string { return Kind + ":" + t.String() }

type storedInput struct {
	Tick string `json:"tick"`
}

// NewJob builds the queue job for a tick. Every job of the kind shares one ordered lane, so
// the queue runs one cleanup at a time, oldest tick first.
func NewJob(t Tick) (queue.NewJob, error) {
	if t.hour.IsZero() {
		return queue.NewJob{}, ErrInvalid
	}
	meta, err := json.Marshal(storedInput{Tick: t.String()})
	if err != nil {
		return queue.NewJob{}, errors.Join(ErrInvalid, err)
	}
	lane := Kind
	return queue.NewJob{
		Key: Key(t), Tenant: Tenant, Kind: Kind, Format: Format, Subject: t.String(),
		Step: string(PassProofs), Meta: meta, OrderKey: &lane, OrderAt: t.hour,
	}, nil
}

// Input decodes a job's stored input.
func Input(meta json.RawMessage) (Tick, error) {
	var input storedInput
	if err := json.Unmarshal(meta, &input); err != nil {
		return Tick{}, ErrInvalid
	}
	hour, err := time.Parse(tickLayout, input.Tick)
	if err != nil {
		return Tick{}, ErrInvalid
	}
	return Tick{hour: hour.UTC()}, nil
}

// remaining returns the passes a job at step still has to run.
func remaining(step string) ([]Pass, error) {
	if step == StepSwept {
		return nil, nil
	}
	passes := Passes()
	at := slices.Index(passes, Pass(step))
	if at < 0 {
		return nil, ErrInvalid
	}
	return passes[at:], nil
}

// following returns the step after pass.
func following(pass Pass) string {
	passes := Passes()
	if at := slices.Index(passes, pass); at >= 0 && at+1 < len(passes) {
		return string(passes[at+1])
	}
	return StepSwept
}

// Disposition is what happened to one candidate row. The set is closed.
type Disposition string

// The dispositions.
const (
	// Removed means the row was deleted.
	Removed Disposition = "removed"
	// KeptRecent means the row's time had not come when it was checked.
	KeptRecent Disposition = "kept_recent"
	// KeptActive means the identity is linked and in use.
	KeptActive Disposition = "kept_active"
	// KeptLinked means the identity names an account.
	KeptLinked Disposition = "kept_linked"
	// KeptRunning means the identity has a running inbox row.
	KeptRunning Disposition = "kept_running"
	// KeptMalformed means the row lacks a field the delete needs.
	KeptMalformed Disposition = "kept_malformed"
	// KeptForeign means the row is in a collection this job does not own.
	KeptForeign Disposition = "kept_foreign"
	// KeptOwnerDeleting means the row's account is being deleted: the store refused the
	// write, and the account deletion removes the row itself.
	KeptOwnerDeleting Disposition = "kept_owner_deleting"
	// Gone means the row no longer existed.
	Gone Disposition = "gone"
)

// Dispositions lists every disposition.
func Dispositions() []Disposition {
	return []Disposition{
		Removed, KeptRecent, KeptActive, KeptLinked, KeptRunning, KeptMalformed, KeptForeign, KeptOwnerDeleting, Gone,
	}
}

// FromVerdict turns a rule's verdict into the disposition it leads to when nothing else
// intervenes.
func FromVerdict(v rules.Verdict) Disposition {
	switch v {
	case rules.Remove:
		return Removed
	case rules.KeepRecent:
		return KeptRecent
	case rules.KeepActive:
		return KeptActive
	case rules.KeepLinked:
		return KeptLinked
	case rules.KeepRunning:
		return KeptRunning
	case rules.KeepMalformed:
		return KeptMalformed
	case rules.KeepForeign:
		return KeptForeign
	case rules.Gone:
		return Gone
	}
	return KeptMalformed
}

// Config is the kind's policy. Both values are checked where they are made.
type Config struct {
	Retention rules.Retention
	Budget    rules.Budget
}

// Cut is the pair of instants one attempt decides against: rows that expire are compared
// with Now, rows that are retained with Cutoff.
type Cut struct{ Now, Cutoff time.Time }

func (c Config) cut(now time.Time) Cut {
	now = now.UTC()
	return Cut{Now: now, Cutoff: c.Retention.Cutoff(now)}
}

// Decide applies the rule for the candidate's pass to the facts the scan returned. It also
// returns the account a removal must be fenced on, when the pass has one. The store checks
// again, in the same atomic step as the delete, whatever can change in between.
func Decide(c Candidate, cut Cut) (rules.Verdict, string) {
	switch c.Pass {
	case PassProofs:
		return rules.Proof(rules.ProofFacts{Owner: c.Owner, ExpiresAt: c.At}, cut.Now), c.Owner
	case PassIdentities:
		facts := rules.IdentityFacts{Exists: true, Active: c.Active, Linked: c.Linked, LastInboundAt: c.At}
		return rules.Identity(facts, cut.Cutoff), ""
	case PassInbox:
		return rules.Inbox(rules.InboxFacts{Path: c.Path, Status: c.Status, DoneAt: c.At}, cut.Cutoff), ""
	case PassWaitlist:
		return rules.Waitlist(rules.WaitlistFacts{Path: c.Path, ExpiresAt: c.At}, cut.Now)
	}
	return rules.KeepForeign, ""
}

// Tally is what one pass did.
type Tally struct {
	// Examined counts rows the pass looked at, Removed the ones it deleted.
	Examined, Removed int
	// Kept counts the rows left in place, by why.
	Kept map[Disposition]int
	// OldestKept is the retention time of the oldest row the latest attempt left in place;
	// zero when it left none.
	OldestKept time.Time
	// Exhausted is true when the latest attempt reached the end of the pass's candidates.
	Exhausted bool
}

func (t *Tally) count(d Disposition, at time.Time) {
	t.Examined++
	if d == Removed {
		t.Removed++
		return
	}
	if t.Kept == nil {
		t.Kept = make(map[Disposition]int)
	}
	t.Kept[d]++
	if d != Gone && t.OldestKept.IsZero() {
		t.OldestKept = at
	}
}

// Receipt is the job's checkpoint: what the run did, per pass. It holds counts and times,
// never a path, an account or a message.
type Receipt struct {
	RetentionDays, Limit, Examine int
	// Attempts counts the attempts that contributed, and Now is the latest one's clock.
	Attempts int
	Now      time.Time
	Passes   map[Pass]Tally
}

// begin records one more attempt under cfg at now.
func (r *Receipt) begin(cfg Config, now time.Time) {
	r.RetentionDays, r.Limit, r.Examine = cfg.Retention.Days(), cfg.Budget.Limit(), cfg.Budget.Examine()
	r.Attempts++
	r.Now = now.UTC()
	if r.Passes == nil {
		r.Passes = make(map[Pass]Tally)
	}
}

// add folds one attempt's tally of a pass into the receipt: counts add up, and the
// position facts are the latest attempt's.
func (r *Receipt) add(pass Pass, attempt Tally) {
	total := r.Passes[pass]
	total.Examined += attempt.Examined
	total.Removed += attempt.Removed
	for d, n := range attempt.Kept {
		if total.Kept == nil {
			total.Kept = make(map[Disposition]int)
		}
		total.Kept[d] += n
	}
	total.OldestKept, total.Exhausted = attempt.OldestKept, attempt.Exhausted
	r.Passes[pass] = total
}

type storedTally struct {
	Examined   int            `json:"examined"`
	Removed    int            `json:"removed"`
	Kept       map[string]int `json:"kept,omitempty"`
	OldestKept *time.Time     `json:"oldest_kept,omitempty"`
	Exhausted  bool           `json:"exhausted"`
}

type storedReceipt struct {
	RetentionDays int                    `json:"retention_days"`
	Limit         int                    `json:"limit"`
	Examine       int                    `json:"examine"`
	Attempts      int                    `json:"attempts"`
	Now           time.Time              `json:"now"`
	Passes        map[string]storedTally `json:"passes"`
}

// Checkpoint encodes a receipt for Run.Save.
func Checkpoint(r Receipt) (json.RawMessage, error) {
	if r.Attempts < 1 || r.RetentionDays < rules.Floor {
		return nil, ErrInvalid
	}
	out := storedReceipt{
		RetentionDays: r.RetentionDays, Limit: r.Limit, Examine: r.Examine, Attempts: r.Attempts, Now: r.Now,
		Passes: make(map[string]storedTally, len(r.Passes)),
	}
	for pass, tally := range r.Passes {
		row := storedTally{Examined: tally.Examined, Removed: tally.Removed, Exhausted: tally.Exhausted}
		if !tally.OldestKept.IsZero() {
			oldest := tally.OldestKept.UTC()
			row.OldestKept = &oldest
		}
		for d, n := range tally.Kept {
			if row.Kept == nil {
				row.Kept = make(map[string]int)
			}
			row.Kept[string(d)] = n
		}
		out.Passes[string(pass)] = row
	}
	return json.Marshal(out)
}

// Stored returns the receipt a checkpoint holds. ok is false for a job that has saved
// nothing yet and for a checkpoint that is not a receipt of at least one attempt.
func Stored(checkpoint json.RawMessage) (Receipt, bool) {
	var in storedReceipt
	if json.Unmarshal(checkpoint, &in) != nil || in.Attempts < 1 || in.RetentionDays < rules.Floor {
		return Receipt{}, false
	}
	r := Receipt{
		RetentionDays: in.RetentionDays, Limit: in.Limit, Examine: in.Examine, Attempts: in.Attempts, Now: in.Now,
		Passes: make(map[Pass]Tally, len(in.Passes)),
	}
	for pass, row := range in.Passes {
		tally := Tally{Examined: row.Examined, Removed: row.Removed, Exhausted: row.Exhausted}
		if row.OldestKept != nil {
			tally.OldestKept = *row.OldestKept
		}
		for d, n := range row.Kept {
			if tally.Kept == nil {
				tally.Kept = make(map[Disposition]int)
			}
			tally.Kept[Disposition(d)] = n
		}
		r.Passes[Pass(pass)] = tally
	}
	return r, true
}

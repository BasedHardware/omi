package docstore

import (
	"context"
	"errors"
	"io"
	"maps"
	"slices"
	"strings"
	"sync"
	"time"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/protobuf/types/known/timestamppb"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ErrDeletedTimeMode names a setting that is neither off nor on.
var ErrDeletedTimeMode = errors.New("docstore: DELETED_TIME_ENABLED must be off or on")

// ErrTimeWaiting distinguishes a reversible hold from a final privacy refusal.
var ErrTimeWaiting = errors.New("docstore: waiting for a deleted time decision")

// ParseDeletedTime reads the setting. Empty is off.
func ParseDeletedTime(raw string) (bool, error) {
	switch raw {
	case "", "off":
		return false, nil
	case "on":
		return true, nil
	default:
		return false, ErrDeletedTimeMode
	}
}

// The Python twins are backend/config/deleted_time.py and backend/database/deleted_time.py.
// Both rules run backend/tests/fixtures/deleted_time_cases.json.
const (
	deletedTimeMargin  = 24 * time.Hour
	deletedTimeRefresh = time.Minute
	deletedTimeRetry   = 10 * time.Second
	// Two renewals may fail. A longer lease would let a process go on without a new time for as long.
	deletedTimeLease = 150 * time.Second
	// How old the last list may get when nothing can be read. What a process may miss at most.
	deletedTimeOld  = 30 * time.Minute
	deletedTimeList = 10 * time.Second
	// The first list may hold up the start of a process this long.
	deletedTimeFirst   = 3 * time.Second
	deletedTimeAccount = time.Second
	deletedTimeRows    = "deletion_times"
	deletedTimeHeld    = "deletion_held"
	// A waiting chunk is asked about often. Its row is written again after this long.
	deletedTimeNoted = time.Hour
	// An upload that was stored until this long after a time was set may have passed a door that did not know the time yet.
	// Nothing stored says whether its app marks the clocks it guessed, so its date is not proven.
	deletedTimeSettled = time.Hour
	// What one commit takes.
	deletedTimeWrites = 500
	// Far ahead as seconds, and 1973 as milliseconds: from here on a number is no recording time.
	deletedTimeNone = 1e11
)

// DeletedTimeEvents receives what an operator must see. Every field may be nil.
type DeletedTimeEvents struct {
	// Judged gets keep, hold or unreadable for each check of an account that has a deleted time.
	Judged func(verdict string)
	// Listed gets the number of accounts after each new list.
	Listed func(accounts int)
	// Alarm gets refresh_failed, direct_lookup, old_list or not_listed, without an account.
	Alarm func(kind string, err error)
}

// deletedTimes keeps the whole list of accounts in memory, so that no check reads anything because of it.
type deletedTimes struct {
	list   func(context.Context) (map[string]*pb.Document, error)
	read   func(context.Context, string) (*pb.Document, error)
	hold   func(context.Context, string, []DeletionBinding, time.Time) error
	clock  clock.Clock
	events DeletedTimeEvents
	stop   context.CancelFunc

	mu           sync.Mutex
	asked        time.Time
	accounts     map[string]*pb.Document
	protect      map[string]bool // extra owners seen while the full list is unavailable
	direct       bool
	old          bool
	allowOldList bool // Disabled independently of the watcher pending rollout approval.
	noted        map[string]time.Time
}

// WatchDeletedTime starts to hold sound from a time that its owner deleted, until Close. It asks for the first list
// before it returns. Without one the process still serves and looks single accounts up.
func (r *DeletionReader) WatchDeletedTime(ctx context.Context, c clock.Clock, events DeletedTimeEvents) {
	d := &deletedTimes{list: r.listDeletedTimes, read: r.readDeletedTime, hold: r.listHeld, clock: c, events: events}
	r.times = d
	fresh := d.refresh(ctx, deletedTimeFirst)
	// The caller's context may end once the process has started.
	ctx, d.stop = context.WithCancel(context.WithoutCancel(ctx))
	go d.renew(ctx, fresh)
}

func (d *deletedTimes) renew(ctx context.Context, fresh bool) {
	for {
		wait := deletedTimeRetry
		if fresh {
			wait = deletedTimeRefresh
		}
		select {
		case <-ctx.Done():
			return
		case <-d.clock.After(wait):
		}
		fresh = d.refresh(ctx, deletedTimeList)
	}
}

// refresh replaces the list. A failed one keeps the last, for as long as the lease runs.
func (d *deletedTimes) refresh(ctx context.Context, limit time.Duration) bool {
	asked := d.clock.Now()
	bounded, stop := context.WithTimeout(ctx, limit)
	defer stop()
	accounts, err := d.list(bounded)
	if err != nil {
		d.mu.Lock()
		d.old = false // so that old_list is said again for as long as the outage goes on
		d.mu.Unlock()
		if ctx.Err() == nil {
			d.alarm("refresh_failed", err)
		}
		return false
	}
	d.mu.Lock()
	d.asked, d.accounts, d.direct, d.old = asked, accounts, false, false
	d.protect = nil
	d.mu.Unlock()
	if d.events.Listed != nil {
		d.events.Listed(len(accounts))
	}
	return true
}

func (d *deletedTimes) alarm(kind string, err error) {
	if d.events.Alarm != nil {
		d.events.Alarm(kind, err)
	}
}

// account answers from memory. Only without a list from the last deletedTimeLease does it look one account up, and it
// reports that transition. If both reads fail, only an explicit opt-in permits the bounded fallback.
func (d *deletedTimes) account(ctx context.Context, uid string) (deletedAccount, error) {
	d.mu.Lock()
	fresh := !d.asked.IsZero() && d.clock.Now().Sub(d.asked) <= deletedTimeLease
	doc := d.accounts[uid]
	entered := !fresh && !d.direct
	d.direct = !fresh
	d.mu.Unlock()
	if !fresh {
		if entered {
			d.alarm("direct_lookup", nil)
		}
		bounded, stop := context.WithTimeout(ctx, deletedTimeAccount)
		defer stop()
		var err error
		if doc, err = d.read(bounded, uid); err != nil {
			var known bool
			if doc, known = d.lastKnown(uid, err); !known {
				return deletedAccount{}, errors.Join(ErrSpanUnknown, err)
			}
		}
	}
	return parseDeletedTime(doc)
}

// lastKnown is what the last list said of this account, until that is deletedTimeOld old. False: there is none so young.
func (d *deletedTimes) lastKnown(uid string, cause error) (*pb.Document, bool) {
	if !d.allowOldList || d.events.Alarm == nil {
		return nil, false
	}
	d.mu.Lock()
	doc, entered := d.accounts[uid], !d.old
	known := !d.asked.IsZero() && d.clock.Now().Sub(d.asked) <= deletedTimeOld
	d.old = d.old || known
	d.mu.Unlock()
	if known && entered {
		d.alarm("old_list", cause)
	}
	return doc, known
}

// check returns nil when these chunks may go on. One that must wait keeps the others.
func (d *deletedTimes) check(ctx context.Context, uid string, chunks []DeletionBinding) error {
	if d == nil || !slices.ContainsFunc(chunks, func(b DeletionBinding) bool { return b.Send }) {
		return nil
	}
	waits, err := d.waiting(ctx, uid, chunks)
	if err != nil {
		return errors.Join(ErrTimeWaiting, err)
	}
	if slices.Contains(waits, true) {
		return errors.Join(ErrTimeWaiting, ErrSpanOverlap)
	}
	return nil
}

// waiting says of each chunk whether it must wait, and returns nothing for an owner without a deleted time. A chunk that
// waits is listed for a person first: one that nobody can find would wait for ever, so without its row the answer is an
// error, and the caller asks again soon.
func (d *deletedTimes) waiting(ctx context.Context, uid string, chunks []DeletionBinding) ([]bool, error) {
	account, err := d.account(ctx, uid)
	if err != nil || len(account.spans) > 0 {
		d.protectWhileDirect(uid)
	}
	if err != nil {
		var unknown []DeletionBinding
		for _, b := range chunks {
			if b.Key != "" {
				b.Unreadable = true
				unknown = append(unknown, b)
			}
		}
		if noteErr := d.note(ctx, uid, unknown); noteErr != nil {
			d.alarm("not_listed", noteErr)
		}
		d.judged("unreadable")
		return nil, ErrSpanUnknown
	}
	if len(account.spans) == 0 {
		return nil, nil
	}
	waits := make([]bool, len(chunks))
	var held []DeletionBinding
	for i, chunk := range chunks {
		if waits[i] = account.holds(chunk); waits[i] {
			chunk.Unproven = !account.proven(chunk)
			held = append(held, chunk)
		}
	}
	if len(held) == 0 {
		d.judged("keep")
		return waits, nil
	}
	if err = d.note(ctx, uid, held); err != nil {
		d.alarm("not_listed", err)
		d.judged("unreadable")
		return nil, ErrSpanUnknown
	}
	d.judged("hold")
	return waits, nil
}

func (d *deletedTimes) judged(verdict string) {
	if d.events.Judged != nil {
		d.events.Judged(verdict)
	}
}

// note lists what waits, unless this process did so within the last hour.
func (d *deletedTimes) note(ctx context.Context, uid string, held []DeletionBinding) error {
	now := d.clock.Now()
	name := func(b DeletionBinding) string { return uid + "/" + b.Key }
	d.mu.Lock()
	maps.DeleteFunc(d.noted, func(_ string, at time.Time) bool { return now.Sub(at) >= deletedTimeNoted })
	held = slices.DeleteFunc(held, func(b DeletionBinding) bool { _, done := d.noted[name(b)]; return done })
	d.mu.Unlock()
	if len(held) == 0 {
		return nil
	}
	// The caller's own limit is for a check from memory.
	bounded, stop := context.WithTimeout(context.WithoutCancel(ctx), deletedTimeAccount)
	defer stop()
	if err := d.hold(bounded, uid, held, now); err != nil {
		return err
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.noted == nil {
		d.noted = map[string]time.Time{}
	}
	for _, b := range held {
		d.noted[name(b)] = now
	}
	return nil
}

// DeletedTimeApplies says whether this owner has a deleted time, so that a caller loads chunks only then.
func (r *DeletionReader) DeletedTimeApplies(ctx context.Context, live Live) (bool, error) {
	if r.times == nil {
		return false, nil
	}
	account, err := r.times.account(ctx, live.Tenant())
	if err != nil {
		r.times.judged("unreadable")
		return false, ErrSpanUnknown
	}
	return len(account.spans) > 0, nil
}

// A direct lookup can find a new hold during an outage. Protect its copies until the next complete refresh.
func (d *deletedTimes) protectWhileDirect(uid string) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if !d.direct {
		return
	}
	if d.protect == nil {
		d.protect = make(map[string]bool)
	}
	d.protect[uid] = true
}

// DeletedTimeOwners includes owners found by direct lookup while the list is unavailable.
func (r *DeletionReader) DeletedTimeOwners() []string {
	if r.times == nil {
		return nil
	}
	r.times.mu.Lock()
	defer r.times.mu.Unlock()
	owners := slices.Collect(maps.Keys(r.times.protect))
	for uid, doc := range r.times.accounts {
		if account, err := parseDeletedTime(doc); err != nil || len(account.spans) > 0 {
			owners = append(owners, uid)
		}
	}
	slices.Sort(owners)
	return slices.Compact(owners)
}

// DeletedTimeWaits says of each chunk whether it waits because its owner deleted that time. It returns nothing for an
// owner without one.
func (r *DeletionReader) DeletedTimeWaits(ctx context.Context, live Live, chunks []DeletionBinding) ([]bool, error) {
	if r.times == nil {
		return nil, nil
	}
	return r.times.waiting(ctx, live.Tenant(), chunks)
}

// listHeld writes the rows that Python's list_held writes (backend/database/deleted_time.py): time, length, device and
// reason, no content.
func (r *DeletionReader) listHeld(ctx context.Context, uid string, held []DeletionBinding, now time.Time) error {
	for page := range slices.Chunk(held, deletedTimeWrites) {
		if err := r.listHeldPage(ctx, uid, page, now); err != nil {
			return err
		}
	}
	return nil
}

func (r *DeletionReader) listHeldPage(ctx context.Context, uid string, held []DeletionBinding, now time.Time) error {
	request := &pb.CommitRequest{Database: r.database}
	text := func(value string) *pb.Value {
		if value == "" {
			return &pb.Value{ValueType: &pb.Value_NullValue{}}
		}
		return &pb.Value{ValueType: &pb.Value_StringValue{StringValue: value}}
	}
	// A time that is none must not keep a person from reading the list.
	number := func(value float64) *pb.Value {
		if !(value > 0 && value < deletedTimeNone) {
			return &pb.Value{ValueType: &pb.Value_NullValue{}}
		}
		return &pb.Value{ValueType: &pb.Value_DoubleValue{DoubleValue: value}}
	}
	for _, b := range held {
		ref, err := Doc("users", uid, deletedTimeHeld, heldRow(b))
		if err != nil {
			return err
		}
		fields := map[string]*pb.Value{
			"what": text("piece"), "start": number(b.Start), "seconds": number(b.End - b.Start), "device": text(b.Device), "reason": text(heldReason(b)),
			"last_at": {ValueType: &pb.Value_TimestampValue{TimestampValue: timestamppb.New(now)}},
		}
		if !b.Stored.IsZero() {
			fields["stored_at"] = &pb.Value{ValueType: &pb.Value_TimestampValue{TimestampValue: timestamppb.New(b.Stored)}}
		}
		request.Writes = append(request.Writes, &pb.Write{
			Operation:  &pb.Write_Update{Update: &pb.Document{Name: r.database + "/documents/" + ref.path, Fields: fields}},
			UpdateMask: &pb.DocumentMask{FieldPaths: slices.Sorted(maps.Keys(fields))},
		})
	}
	_, err := r.client.Commit(ctx, request)
	return classify(err)
}

// DeletedTimeSet reports whether Python's upload door must decide for this owner: a deleted time, one that was let
// through or taken back, or one that cannot be read.
func (r *DeletionReader) DeletedTimeSet(ctx context.Context, live Live) bool {
	if r.times == nil {
		return false
	}
	account, err := r.times.account(ctx, live.Tenant())
	return err != nil || len(account.spans)+len(account.passes)+len(account.lifted) > 0
}

func (r *DeletionReader) listDeletedTimes(ctx context.Context) (map[string]*pb.Document, error) {
	stream, err := r.client.RunQuery(ctx, &pb.RunQueryRequest{
		Parent: r.database + "/documents",
		QueryType: &pb.RunQueryRequest_StructuredQuery{StructuredQuery: &pb.StructuredQuery{
			From: []*pb.StructuredQuery_CollectionSelector{{CollectionId: deletedTimeRows, AllDescendants: true}},
		}},
	})
	if err != nil {
		return nil, classify(err)
	}
	accounts := map[string]*pb.Document{}
	for {
		msg, e := stream.Recv()
		if errors.Is(e, io.EOF) {
			return accounts, nil
		}
		if e != nil {
			return nil, classify(e)
		}
		if doc := msg.GetDocument(); doc != nil {
			// Only users/{uid}/deletion_times/current: the query finds this name anywhere in the database.
			path := strings.Split(strings.TrimPrefix(doc.Name, r.database+"/documents/"), "/")
			if len(path) == 4 && path[0] == "users" && path[3] == "current" {
				accounts[path[1]] = doc
			}
		}
	}
}

// readDeletedTime returns nil only when the database says that there is no document.
func (r *DeletionReader) readDeletedTime(ctx context.Context, uid string) (*pb.Document, error) {
	ref, err := Doc("users", uid, deletedTimeRows, "current")
	if err != nil {
		return nil, err
	}
	docs := map[string]*pb.Document{}
	if err = r.read(ctx, []string{r.database + "/documents/" + ref.path}, docs, "version", "spans", "passes", "lifted", "items"); err != nil {
		return nil, err
	}
	doc, answered := docs[r.database+"/documents/"+ref.path]
	if !answered {
		return nil, io.ErrUnexpectedEOF
	}
	return doc, nil
}

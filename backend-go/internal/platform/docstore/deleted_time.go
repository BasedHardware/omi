package docstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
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
	deletedTimeList  = 10 * time.Second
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
	// Alarm gets refresh_failed, direct_lookup or not_listed, without an account.
	Alarm func(kind string, err error)
}

// deletedAccount is what an owner deleted, what of it a person let through since, and which of these times were taken
// back. A pass opens a time that still stands. One taken back does not: another can cover the same sound. Items are single
// things without a time that a person let through, by the name of their row. Before settled no upload is proven.
type deletedAccount struct {
	spans, passes, lifted []deletedInterval
	items                 []string
	settled               time.Time
}

// proven says that the time of a chunk is worth something: its recorder did not doubt it, its sender marks the times that
// it guesses, and it came in after the upload door knew the deleted time.
func (a deletedAccount) proven(b DeletionBinding) bool {
	return !b.Untrusted && !b.Unproven && (b.Arrived.IsZero() || !b.Arrived.Before(a.settled))
}

// deletedTimes keeps the whole list of accounts in memory, so that no check reads anything because of it.
type deletedTimes struct {
	list   func(context.Context) (map[string]*pb.Document, error)
	read   func(context.Context, string) (*pb.Document, error)
	hold   func(context.Context, string, []DeletionBinding, time.Time) error
	clock  clock.Clock
	events DeletedTimeEvents
	stop   context.CancelFunc

	mu       sync.Mutex
	asked    time.Time
	accounts map[string]*pb.Document
	direct   bool
	noted    map[string]time.Time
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
		if ctx.Err() == nil {
			d.alarm("refresh_failed", err)
		}
		return false
	}
	d.mu.Lock()
	d.asked, d.accounts, d.direct = asked, accounts, false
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
// says so once each time a process starts to do that.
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
			return deletedAccount{}, errors.Join(ErrSpanUnknown, err)
		}
	}
	return parseDeletedTime(doc)
}

// check returns nil when these chunks may go on. One that must wait keeps the others.
func (d *deletedTimes) check(ctx context.Context, uid string, chunks []DeletionBinding) error {
	if d == nil || !slices.ContainsFunc(chunks, func(b DeletionBinding) bool { return b.Send }) {
		return nil
	}
	waits, err := d.waiting(ctx, uid, chunks)
	if err == nil && slices.Contains(waits, true) {
		return ErrSpanOverlap
	}
	return err
}

// waiting says of each chunk whether it must wait, and returns nothing for an owner without a deleted time. A chunk that
// waits is listed for a person first: one that nobody can find would wait for ever, so without its row the answer is an
// error, and the caller asks again soon.
func (d *deletedTimes) waiting(ctx context.Context, uid string, chunks []DeletionBinding) ([]bool, error) {
	account, err := d.account(ctx, uid)
	if err != nil {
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
		request.Writes = append(request.Writes, &pb.Write{
			Operation:  &pb.Write_Update{Update: &pb.Document{Name: r.database + "/documents/" + ref.path, Fields: fields}},
			UpdateMask: &pb.DocumentMask{FieldPaths: slices.Sorted(maps.Keys(fields))},
		})
	}
	_, err := r.client.Commit(ctx, request)
	return classify(err)
}

// dated says that the bounds can be those of a recording.
func dated(b DeletionBinding) bool {
	return b.Start > 0 && b.Start < deletedTimeNone && b.End > b.Start && b.End-b.Start < deletedTimeNone
}

func heldReason(b DeletionBinding) string {
	if b.Untrusted || b.Unproven || !dated(b) {
		return "no_sure_date"
	}
	return "deleted_time"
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

func parseDeletedTime(doc *pb.Document) (deletedAccount, error) {
	if doc == nil {
		return deletedAccount{}, nil
	}
	if version, ok := doc.Fields["version"].GetValueType().(*pb.Value_IntegerValue); !ok || version.IntegerValue != 1 {
		return deletedAccount{}, ErrSpanUnknown
	}
	var account deletedAccount
	for name, into := range map[string]*[]deletedInterval{"spans": &account.spans, "passes": &account.passes, "lifted": &account.lifted} {
		value := doc.Fields[name]
		if value == nil && name != "spans" {
			continue
		}
		var err error
		if *into, err = deletedTimeSpans(value); err != nil {
			return deletedAccount{}, err
		}
	}
	account.settled = deletedTimeSettles(doc.Fields["spans"])
	if value := doc.Fields["items"]; value != nil {
		list, ok := value.GetValueType().(*pb.Value_ArrayValue)
		if !ok {
			return deletedAccount{}, ErrSpanUnknown
		}
		for _, row := range list.ArrayValue.GetValues() {
			item, ok := row.GetMapValue().GetFields()["item"].GetValueType().(*pb.Value_StringValue)
			if !ok {
				return deletedAccount{}, ErrSpanUnknown
			}
			account.items = append(account.items, item.StringValue)
		}
	}
	return account, nil
}

// deletedTimeSettles is when an upload can be proven again: an hour after the latest time was set, and never if one of
// them does not say when that was.
func deletedTimeSettles(spans *pb.Value) (settled time.Time) {
	for _, row := range spans.GetArrayValue().GetValues() {
		set := row.GetMapValue().GetFields()["set_at"].GetTimestampValue()
		if !set.IsValid() {
			return time.Date(9999, 1, 1, 0, 0, 0, 0, time.UTC)
		}
		if at := set.AsTime().Add(deletedTimeSettled); at.After(settled) {
			settled = at
		}
	}
	return settled
}

// heldRow is the name of a chunk's row in the list for a person, as in Python (item_id in config/deleted_time.py).
func heldRow(b DeletionBinding) string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte("piece:"+b.Key)))[:32]
}

func deletedTimeSpans(value *pb.Value) ([]deletedInterval, error) {
	list, ok := value.GetValueType().(*pb.Value_ArrayValue)
	if !ok {
		return nil, ErrSpanUnknown
	}
	var spans []deletedInterval
	for _, row := range list.ArrayValue.GetValues() {
		fields := row.GetMapValue().GetFields()
		// Only a stored null start means "everything before". A row that lost its start must not grow into it.
		start, end := fields["start"], fields["end"].GetTimestampValue()
		_, everything := start.GetValueType().(*pb.Value_NullValue)
		span := deletedInterval{}
		if end == nil || !end.IsValid() || (!everything && !start.GetTimestampValue().IsValid()) {
			return nil, ErrSpanUnknown
		}
		span.end = end.AsTime()
		if !everything {
			if span.start = start.GetTimestampValue().AsTime(); !span.start.Before(span.end) {
				return nil, ErrSpanUnknown
			}
		}
		spans = append(spans, span)
	}
	return spans, nil
}

// holds says whether a piece waits. One whose time is not proven waits for as long as the account has a deleted time:
// it is neither published nor erased.
func (a deletedAccount) holds(b DeletionBinding) bool {
	if len(a.spans) == 0 || slices.Contains(a.items, heldRow(b)) {
		return false
	}
	if !dated(b) {
		return true
	}
	start, end := captureInstant(b.Start), captureInstant(b.End)
	if slices.ContainsFunc(a.passes, func(s deletedInterval) bool { return !start.Before(s.start) && !end.After(s.end) }) {
		return false
	}
	if !a.proven(b) {
		return true
	}
	start, end = start.Add(-deletedTimeMargin), end.Add(deletedTimeMargin)
	return slices.ContainsFunc(a.spans, func(s deletedInterval) bool { return s.start.Before(end) && start.Before(s.end) })
}

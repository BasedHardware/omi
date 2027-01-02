package docstore

import (
	"context"
	"errors"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"cloud.google.com/go/firestore"
)

// TenantReadTx is valid only inside its read callback. Paths are collection/id
// pairs below users/{tenant}. An empty path selects the tenant root.
type TenantReadTx struct {
	tx            *Tx
	countChildren func(Ref, string, []ScanOrder, []Filter) (int64, error)
}

// tenantLive pins the owner while forwarding both liveness checks to Live.
type tenantLive struct {
	Live
	owner string
}

func (l tenantLive) Tenant() string { return l.owner }

// AdmissionFenced forwards the shell's admission-only check (FencedRead).
func (l tenantLive) AdmissionFenced() bool { return admittedAtGate(l.Live) }

// ReadTenant runs fn in the snapshot that allowed this tenant's fenced read.
func (s *Store) ReadTenant(ctx context.Context, live Live, fn func(TenantReadTx) error) error {
	owner := live.Tenant()
	return s.FencedRead(ctx, tenantLive{Live: live, owner: owner}, owner, func(tx *Tx) error {
		return fn(tx.TenantReader(ctx))
	})
}

// MarkerRead reads one owner's deletion marker: nil fields mean no marker, and an unreadable
// marker is an error. Store.ReadDeletionMarker is one; a shell passes its gate's.
type MarkerRead func(ctx context.Context, owner string) (map[string]any, error)

// ReadTenantThenCheck runs fn in one read-only snapshot and reads the deletion marker after
// it, through marker, instead of inside it. A marker written before the snapshot, or while
// fn runs, refuses the result with ErrOwnerDeleting, and an unreadable one is an error.
// Nothing fn read may escape before a successful return.
//
// The check is as strong as marker: with the gate's cached read, a marker written outside
// the cache's writer fence can go unseen for the cache's TTL, as it can at the gate. Use it
// only where the in-snapshot read of ReadTenant exceeds a route's read budget.
func (s *Store) ReadTenantThenCheck(ctx context.Context, live Live, marker MarkerRead, fn func(TenantReadTx) error) error {
	owner := live.Tenant()
	if err := s.admittedRead(ctx, live, owner, func(tx *Tx) error { return fn(tx.TenantReader(ctx)) }); err != nil {
		return err
	}
	fields, err := marker(ctx, owner)
	if err != nil {
		return err
	}
	if Blocks(fields != nil, fields[markerStatusField]) {
		return ErrOwnerDeleting
	}
	return live.Err()
}

// TenantReader exposes owner-scoped reads inside an existing fenced transaction.
// Like tx, the reader must not escape its callback.
func (tx *Tx) TenantReader(ctx context.Context) TenantReadTx {
	count := func(parent Ref, collection string, orders []ScanOrder, filters []Filter) (int64, error) {
		return tx.countOrdered(ctx, parent, collection, orders, filters)
	}
	return TenantReadTx{tx: tx, countChildren: count}
}

// OfferWrite runs an independent owner-fenced transaction during ReadForOffer.
type OfferWrite func(func(*Tx) error) error

// ReadForOffer projects an admitted owner's page in a read-only snapshot.
// The offer checks deletion in its own later write transaction. With no
// offer, check the marker in the page snapshot before releasing the result.
// Neither callback nor any page data may escape before a successful return.
func (s *Store) ReadForOffer(ctx context.Context, live Live, project func(TenantReadTx, OfferWrite) error) error {
	owner := live.Tenant()
	marker, err := Doc(MarkerCollection, owner)
	if err != nil {
		return err
	}
	return s.admittedRead(ctx, live, owner, func(tx *Tx) error {
		checked := false
		write := func(offer func(*Tx) error) error {
			writeErr := s.Fenced(ctx, live, owner, offer)
			checked = writeErr == nil
			return writeErr
		}
		if projectErr := project(tx.TenantReader(ctx), write); projectErr != nil {
			return projectErr
		}
		if !checked {
			return tx.checkOwner(marker)
		}
		return nil
	})
}

// Get reads a tenant document into dst, reporting false for an absent document.
func (t TenantReadTx) Get(path []string, dst any) (bool, error) {
	ref, err := Doc("users", t.tx.owner, path...)
	if err != nil {
		return false, err
	}
	return t.tx.Get(ref, dst)
}

// RolloutCohorts reads rollout_cohorts/{tenant}, the fenced owner's rollout membership (owner
// data: account erasure deletes it), in the snapshot that passed the fence.
func (t TenantReadTx) RolloutCohorts(dst any) (bool, error) {
	ref, err := Doc("rollout_cohorts", t.tx.owner)
	if err != nil {
		return false, err
	}
	return t.tx.Get(ref, dst)
}

// ScanChildren reads one page under a tenant-relative parent. Row paths
// retain their database-relative form for use with GroupScan.AfterRow.
func (t TenantReadTx) ScanChildren(parent []string, scan GroupScan) ([]ScanRow, error) {
	ref, err := Doc("users", t.tx.owner, parent...)
	if err != nil {
		return nil, err
	}
	return t.tx.ScanChildren(ref, scan)
}

// ScanChildrenEach streams one page under a tenant-relative parent, as Tx.ScanChildrenEach.
func (t TenantReadTx) ScanChildrenEach(parent []string, scan GroupScan, fn func(ScanRow) (bool, error)) error {
	ref, err := Doc("users", t.tx.owner, parent...)
	if err != nil {
		return err
	}
	return t.tx.ScanChildrenEach(ref, scan, fn)
}

// CountChildren counts documents matching every filter in a single direct
// subcollection of users/{tenant}, in the snapshot that passed the fence.
func (t TenantReadTx) CountChildren(subcollection string, filters ...Filter) (int64, error) {
	parent, err := Doc("users", t.tx.owner)
	if err != nil {
		return 0, err
	}
	return t.countChildren(parent, subcollection, nil, filters)
}

// CountChildrenOrdered is CountChildren with the orders a caller's index needs: Firestore
// serves an ordered count from the index of the same query unordered would not use.
func (t TenantReadTx) CountChildrenOrdered(subcollection string, orders []ScanOrder, filters ...Filter) (int64, error) {
	parent, err := Doc("users", t.tx.owner)
	if err != nil {
		return 0, err
	}
	return t.countChildren(parent, subcollection, orders, filters)
}

// Stream is one query over a direct subcollection of users/{tenant}, built as Python builds
// it: a projection, filters, explicit orders only (Firestore adds its own tie break) and a
// limit when Limit is positive.
type Stream struct {
	Collection string
	Fields     []string
	Filters    []Filter
	Orders     []ScanOrder
	Limit      int
}

// StreamChildren streams the rows of one Stream query in the fenced snapshot, as Python's
// query.stream() reads them, and stops the query at the first row fn stops at or fails on.
func (t TenantReadTx) StreamChildren(q Stream, fn func(ScanRow) (bool, error)) error {
	parent, err := Doc("users", t.tx.owner)
	if err != nil {
		return err
	}
	doc := t.tx.store.client.Doc(parent.path)
	if doc == nil || len(q.Fields) == 0 || q.Limit < 0 || q.Collection == "" || strings.Contains(q.Collection, "/") ||
		q.Collection == "." || q.Collection == ".." {
		return ErrPath
	}
	query := doc.Collection(q.Collection).Select(q.Fields...)
	for _, filter := range q.Filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	for _, order := range q.Orders {
		direction := firestore.Asc
		if order.Descending {
			direction = firestore.Desc
		}
		query = query.OrderBy(order.Field, direction)
	}
	if q.Limit > 0 {
		query = query.Limit(q.Limit)
	}
	return t.tx.each(query, fn)
}

// GetPaths reads tenant documents of any collections in one batch of the fenced
// snapshot, each path as Get takes it. Results follow paths; a missing document
// is a zero Snapshot.
func (t TenantReadTx) GetPaths(paths ...[]string) ([]Snapshot, error) {
	docs := make([]*firestore.DocumentRef, len(paths))
	for i, path := range paths {
		ref, err := Doc("users", t.tx.owner, path...)
		if err != nil {
			return nil, err
		}
		docs[i] = t.tx.store.client.Doc(ref.path)
	}
	batch, err := t.tx.tx.GetAll(docs)
	if err != nil {
		return nil, classifyMarkerRead(err)
	}
	return decodeSnapshots(batch, len(paths))
}

// GetMany reads a direct subcollection in the fenced snapshot. Accounting
// meters one read per distinct ID (including misses) in the single batch.
// Results follow ids, including duplicates. Missing documents are zero Snapshots.
func (t TenantReadTx) GetMany(collection string, ids []string) ([]Snapshot, error) {
	if !validSegment(collection) {
		return nil, ErrPath
	}
	if len(ids) == 0 {
		return []Snapshot{}, nil
	}
	positions := make(map[string]int, len(ids))
	docs := make([]*firestore.DocumentRef, 0, len(ids))
	for _, id := range ids {
		if _, seen := positions[id]; seen {
			continue
		}
		ref, err := Doc("users", t.tx.owner, collection, id)
		if err != nil {
			return nil, err
		}
		positions[id] = len(docs)
		docs = append(docs, t.tx.store.client.Doc(ref.path))
	}
	batch, err := t.tx.tx.GetAll(docs)
	if err != nil {
		return nil, classifyMarkerRead(err)
	}
	if len(batch) != len(docs) {
		return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	// Decode duplicate positions independently so callers can edit their maps.
	ordered := make([]*firestore.DocumentSnapshot, len(ids))
	for i, id := range ids {
		ordered[i] = batch[positions[id]]
	}
	return decodeSnapshots(ordered, len(ids))
}

const maxDeletedLookups = 5000

// ErrDeletionsUnread marks a failed read of the deletion markers. A retry can succeed.
var ErrDeletionsUnread = errors.New("docstore: deletion markers could not be read")

// DeletedSet tells, for each conversation checked in one snapshot, whether it has a deletion
// marker. An ID that Firestore cannot store is left out: it names no conversation.
type DeletedSet map[string]bool

// Names reports whether ids holds a conversation that was checked.
func (d DeletedSet) Names(ids []string) bool {
	return slices.ContainsFunc(ids, func(id string) bool { _, checked := d[id]; return checked })
}

// All reports whether ids holds a checked conversation and every one of them is deleted.
func (d DeletedSet) All(ids []string) bool {
	return d.Names(ids) && !slices.ContainsFunc(ids, func(id string) bool { gone, checked := d[id]; return checked && !gone })
}

// StorableID reports whether Firestore accepts id as a document ID.
func StorableID(id string) bool {
	reserved := len(id) >= 4 && strings.HasPrefix(id, "__") && strings.HasSuffix(id, "__")
	return validSegment(id) && !reserved && len(id) <= 1500 && utf8.ValidString(id)
}

// DeletedConversations reports which of these conversations have a deletion marker in the
// fenced snapshot, at one read per distinct ID. A marker left by a merge counts too. More
// than 5,000 conversations is an error, because a partial answer would show deleted content.
func (t TenantReadTx) DeletedConversations(ids []string) (DeletedSet, error) {
	ids = slices.DeleteFunc(slices.Sorted(slices.Values(ids)), func(id string) bool { return !StorableID(id) })
	ids = slices.Compact(ids)
	if len(ids) > maxDeletedLookups {
		return nil, errors.New("docstore: too many conversations to check for deletion")
	}
	deleted := make(DeletedSet, len(ids))
	for chunk := range slices.Chunk(ids, 100) {
		markers, err := t.GetMany("deleted_conversations", chunk)
		if err != nil {
			return nil, errors.Join(ErrDeletionsUnread, err)
		}
		for i, marker := range markers {
			deleted[chunk[i]] = marker.Exists
		}
	}
	return deleted, nil
}

// newestMarkers is how many of the latest markers NewestDeletion reads to look past merges.
const newestMarkers = 10

// NewestDeletion returns the latest deletion marker in the fenced snapshot that a merge alone did
// not leave, or no row, at up to ten reads. A merge moves its words to another conversation, and
// deleting that one writes a marker of its own. Ten merges in a row can hide an older deletion,
// so the latest marker answers then. Every writer of a marker sets deleted_at.
func (t TenantReadTx) NewestDeletion() ([]ScanRow, error) {
	// The path order must follow the field's, or the query needs an index of its own.
	rows, err := t.ScanChildren(nil, GroupScan{
		Collection: "deleted_conversations", Fields: []string{"deleted_at", "kept_by_merge", "sync_merged_into"}, Limit: newestMarkers,
		Orders: []ScanOrder{{Field: "deleted_at", Descending: true}}, DocumentIDDescending: true,
	})
	if err != nil {
		return nil, errors.Join(ErrDeletionsUnread, err)
	}
	if i := slices.IndexFunc(rows, func(row ScanRow) bool { return !mergeMarker(row.Fields) }); i >= 0 {
		return rows[i : i+1], nil
	}
	if len(rows) < newestMarkers {
		return nil, nil
	}
	return rows[:1], nil
}

// mergeMarker is MERGE_FIELDS of backend/database/conversation_markers.py. A field of another
// type is not read as a merge, and neither is a marker without a readable time.
func mergeMarker(fields map[string]any) bool {
	kept, keptOK := fields["kept_by_merge"].(bool)
	into, intoOK := fields["sync_merged_into"].(string)
	_, dated := fields["deleted_at"].(time.Time)
	readable := (keptOK || fields["kept_by_merge"] == nil) && (intoOK || fields["sync_merged_into"] == nil)
	return dated && readable && (kept || into != "")
}

// maxMasked is the largest set of ids Firestore takes in one "in" filter.
const maxMasked = 30

// GetMasked is GetMany with a field mask, for rows whose other fields are large. The
// batch lookup takes no mask in a transaction, so each 30 distinct ids are one query.
func (t TenantReadTx) GetMasked(collection string, ids, fields []string) ([]Snapshot, error) {
	if !validSegment(collection) || len(fields) == 0 {
		return nil, ErrPath
	}
	client := t.tx.store.client
	var refs []*firestore.DocumentRef
	positions := make(map[string][]int, len(ids))
	for i, id := range ids {
		ref, err := Doc("users", t.tx.owner, collection, id)
		if err != nil {
			return nil, err
		}
		if positions[id] = append(positions[id], i); len(positions[id]) == 1 {
			refs = append(refs, client.Doc(ref.path))
		}
	}
	out := make([]Snapshot, len(ids))
	for batch := range slices.Chunk(refs, maxMasked) {
		query := batch[0].Parent.Select(fields...).Where(firestore.DocumentID, "in", batch)
		err := t.tx.each(query, func(row ScanRow) (bool, error) {
			for _, i := range positions[row.Path[strings.LastIndex(row.Path, "/")+1:]] {
				out[i] = Snapshot{Exists: true, Fields: maps.Clone(row.Fields), UpdateTime: row.UpdateTime}
			}
			return false, nil
		})
		if err != nil {
			return nil, err
		}
	}
	return out, nil
}

// BatchAdmission is the projection used to distinguish a plan hold from active work.
type BatchAdmission struct {
	Conversation string  `firestore:"conversation_id"`
	State        string  `firestore:"state"`
	Recovery     string  `firestore:"recovery_state"`
	Available    float64 `firestore:"available_at"`
	LeaseUntil   float64 `firestore:"lease_until"`
	Ready        float64 `firestore:"ready_at"`
	Decision     struct {
		Outcome string `firestore:"outcome"`
		Reason  string `firestore:"reason"`
	} `firestore:"compute_decision"`
}

// BatchAdmissionJobs reads only the fenced owner's current transcription evidence.
func (t TenantReadTx) BatchAdmissionJobs(stage string, ids []string, limit int) ([]BatchAdmission, error) {
	if (stage != "dev" && stage != "prod") || len(ids) == 0 || len(ids) > 30 || limit < 1 || limit > 256 {
		return nil, ErrPath
	}
	q := t.tx.store.client.Collection("batch_pipeline_"+stage+"_jobs").
		Where("owner_id", "==", t.tx.owner).Where("conversation_id", "in", ids).
		Select("conversation_id", "state", "compute_decision", "recovery_state", "available_at", "lease_until", "ready_at").Limit(limit)
	docs, err := t.tx.tx.Documents(q).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	rows := make([]BatchAdmission, len(docs))
	for i, d := range docs {
		if err := d.DataTo(&rows[i]); err != nil {
			return nil, &CallError{Kind: KindRejected, Code: "Undecodable"}
		}
	}
	return rows, nil
}

// RecentPendingAudio projects one page of the fenced owner's pending queue. The
// owner_key is scheduler.owner_key, derived here rather than supplied by the caller.
func (t TenantReadTx) RecentPendingAudio(stage string, since float64, limit int) ([]map[string]any, error) {
	if (stage != "dev" && stage != "prod") || limit < 1 || limit > 160 {
		return nil, ErrPath
	}
	q := t.tx.store.client.Collection("batch_pipeline_"+stage+"_jobs").
		Where("owner_key", "==", digest(t.tx.owner)).Where("merge_pending", "==", true).
		Where("capture_at", ">=", since).OrderBy("capture_at", firestore.Asc).OrderBy("segment_id", firestore.Asc).
		Select("capture_at", "duration_seconds", "enqueued_at", "state", "compute_decision", "recovery_state").Limit(limit)
	var rows []map[string]any
	err := t.tx.each(q, func(r ScanRow) (bool, error) {
		rows = append(rows, r.Fields)
		return false, nil
	})
	return rows, err
}

// HoldClear reads the legal hold in this same deletion-fenced snapshot.
func (t TenantReadTx) HoldClear() (bool, error) {
	ref, err := Doc("legal_holds", t.tx.owner)
	if err != nil {
		return false, err
	}
	var state DeletionState
	if _, err = t.tx.Get(ref, &state.Hold); err != nil {
		return false, err
	}
	return state.HoldClear(), nil
}

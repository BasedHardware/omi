// Package messagingstore implements messagingmaint.Store on Firestore: the scans and deletes
// of the messaging retention cleanup, over the same collections the Python backend writes
// (backend/database/messaging.py).
//
//   - Every scan is ordered by the pass's time, then by path, and resumes from a cursor.
//   - A delete of an account's document runs in docstore.Fenced on that account, so the
//     store itself refuses it while the account is being deleted.
//   - Deletes under channel_identities run in docstore.InTree, scoped to one identity.
//   - Every failure is classified, so the queue knows whether to retry or stop.
package messagingstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// The collections and fields, named exactly as Python stores them.
const (
	proofsCollection     = "channel_link_proofs"
	identitiesCollection = "channel_identities"
	inboxCollection      = "inbox"
	waitlistCollection   = "channel_waitlist"

	fieldOwner       = "uid"
	fieldExpiresAt   = "expires_at"
	fieldActive      = "active"
	fieldLastInbound = "last_inbound_at"
	fieldStatus      = "status"
	fieldDoneAt      = "done_at"
	fieldPending     = "cleanup_pending"
)

// The causes this adapter returns.
const (
	// CauseUnavailable means Firestore could not serve the call now.
	CauseUnavailable queue.Cause = "messaging_cleanup_unavailable"
	// CauseRejected means Firestore refused the call and will refuse it again: a missing
	// permission or index, or an invalid request.
	CauseRejected queue.Cause = "messaging_cleanup_rejected"
)

// Causes lists every cause this adapter returns, for the kind's declaration.
func Causes() []queue.Cause { return []queue.Cause{CauseUnavailable, CauseRejected} }

type documents interface {
	ReadGlobal(context.Context, docstore.Ref, any) (bool, error)
	ScanCollection(context.Context, docstore.GroupScan) ([]docstore.ScanRow, error)
	ScanGroup(context.Context, docstore.GroupScan) ([]docstore.ScanRow, error)
	Fenced(context.Context, docstore.Live, string, func(*docstore.Tx) error) error
	InTree(context.Context, docstore.Ref, func(*docstore.Tree) error) error
}

// Store reads and deletes the cleanup's rows.
type Store struct {
	Docs documents
}

// account is the docstore.Live of one fenced delete. The cleanup's job belongs to no
// account, so its guard cannot name the owner; the adapter checks the guard itself before
// each call, and the deletion marker read inside the transaction is the protection.
type account string

func (a account) Tenant() string { return string(a) }
func (account) Err() error       { return nil }

// Candidates returns one page of a pass, oldest first.
func (s Store) Candidates(ctx context.Context, g queue.Guarded, q messagingmaint.Query) ([]messagingmaint.Candidate, error) {
	if err := g.Err(); err != nil {
		return nil, err
	}
	scan, group := scanFor(q)
	if scan.Collection == "" || q.Limit < 1 || q.Limit > rules.MaxPage {
		return nil, queue.Classify(docstore.ErrPath, queue.Fail(CauseRejected))
	}
	read := s.Docs.ScanCollection
	if group {
		read = s.Docs.ScanGroup
	}
	rows, err := read(ctx, scan)
	if err != nil {
		return nil, classify(err)
	}
	page := make([]messagingmaint.Candidate, 0, len(rows))
	for _, row := range rows {
		page = append(page, candidate(q.Pass, row))
	}
	return page, nil
}

// scanFor builds the stored filter of a pass. The filters are Python's; the order is the
// one Firestore applies to them implicitly, stated so a cursor can resume it.
func scanFor(q messagingmaint.Query) (docstore.GroupScan, bool) {
	var scan docstore.GroupScan
	group := false
	at := ""
	switch q.Pass {
	case messagingmaint.PassProofs:
		scan.Collection, at = proofsCollection, fieldExpiresAt
		scan.Filters = []docstore.Filter{{Field: fieldExpiresAt, Operator: "<=", Value: q.Cut.Now}}
		scan.Fields = []string{fieldOwner, fieldExpiresAt}
	case messagingmaint.PassIdentities:
		scan.Collection, at = identitiesCollection, fieldLastInbound
		scan.Filters = []docstore.Filter{
			{Field: fieldActive, Operator: "==", Value: false},
			{Field: fieldLastInbound, Operator: "<=", Value: q.Cut.Cutoff},
		}
		scan.Fields = []string{fieldActive, fieldOwner, fieldLastInbound}
	case messagingmaint.PassInbox:
		scan.Collection, at, group = inboxCollection, fieldDoneAt, true
		scan.Filters = []docstore.Filter{
			{Field: fieldStatus, Operator: "==", Value: rules.StatusDone},
			{Field: fieldDoneAt, Operator: "<=", Value: q.Cut.Cutoff},
		}
		scan.Fields = []string{fieldStatus, fieldDoneAt}
	case messagingmaint.PassWaitlist:
		scan.Collection, at, group = waitlistCollection, fieldExpiresAt, true
		scan.Filters = []docstore.Filter{{Field: fieldExpiresAt, Operator: "<=", Value: q.Cut.Now}}
		scan.Fields = []string{fieldExpiresAt}
	}
	scan.Orders = []docstore.ScanOrder{{Field: at}}
	scan.Limit = q.Limit
	if q.After.Path != "" {
		scan.After, scan.AfterPath = []any{q.After.At}, q.After.Path
	}
	return scan, group
}

func candidate(pass messagingmaint.Pass, row docstore.ScanRow) messagingmaint.Candidate {
	c := messagingmaint.Candidate{Pass: pass, Path: row.Path}
	switch pass {
	case messagingmaint.PassProofs:
		c.At = timeOf(row.Fields[fieldExpiresAt])
		c.Owner = textOf(row.Fields[fieldOwner])
	case messagingmaint.PassIdentities:
		c.At = timeOf(row.Fields[fieldLastInbound])
		c.Active, c.Linked = truthy(row.Fields[fieldActive]), truthy(row.Fields[fieldOwner])
	case messagingmaint.PassInbox:
		c.At = timeOf(row.Fields[fieldDoneAt])
		c.Status = textOf(row.Fields[fieldStatus])
	case messagingmaint.PassWaitlist:
		c.At = timeOf(row.Fields[fieldExpiresAt])
	}
	return c
}

// Remove deletes one candidate, checking again whatever can change since the scan.
func (s Store) Remove(ctx context.Context, g queue.Guarded, c messagingmaint.Candidate, cut messagingmaint.Cut) (messagingmaint.Disposition, error) {
	if err := g.Err(); err != nil {
		return "", err
	}
	ref, ok := refOf(c.Path)
	if !ok {
		return messagingmaint.KeptMalformed, nil
	}
	switch c.Pass {
	case messagingmaint.PassProofs:
		if c.Path != proofsCollection+"/"+lastSegment(c.Path) {
			return messagingmaint.KeptForeign, nil
		}
		mirror, usable := docOf("users", c.Owner, proofsCollection, lastSegment(c.Path))
		if !usable {
			return messagingmaint.KeptMalformed, nil
		}
		return s.fencedDelete(ctx, c, cut, ref, mirror)
	case messagingmaint.PassWaitlist:
		_, owner := rules.Waitlist(rules.WaitlistFacts{Path: c.Path, ExpiresAt: c.At}, cut.Now)
		if owner == "" || owner != c.Owner {
			return messagingmaint.KeptForeign, nil
		}
		return s.fencedDelete(ctx, c, cut, ref)
	case messagingmaint.PassIdentities:
		return s.purge(ctx, g, ref, cut)
	case messagingmaint.PassInbox:
		return s.deleteInboxRow(ctx, c.Path, ref, cut)
	}
	return messagingmaint.KeptForeign, nil
}

// fencedDelete deletes an account's documents in one transaction that first reads the
// account's deletion marker. An account being deleted keeps its rows: the deletion removes
// them itself.
func (s Store) fencedDelete(ctx context.Context, c messagingmaint.Candidate, cut messagingmaint.Cut, ref docstore.Ref, mirrors ...docstore.Ref) (messagingmaint.Disposition, error) {
	var result messagingmaint.Disposition
	err := s.Docs.Fenced(ctx, account(c.Owner), c.Owner, func(tx *docstore.Tx) error {
		var fields map[string]any
		found, err := tx.Get(ref, &fields)
		if err != nil {
			return err
		}
		if !found {
			result = messagingmaint.Gone
			return nil
		}
		current := candidate(c.Pass, docstore.ScanRow{Path: c.Path, Fields: fields})
		verdict, owner := messagingmaint.Decide(current, cut)
		result = messagingmaint.FromVerdict(verdict)
		if verdict != rules.Remove {
			return nil
		}
		if owner != c.Owner {
			result = messagingmaint.KeptForeign
			return nil
		}
		if err := tx.Delete(ref); err != nil {
			return err
		}
		for _, ref := range mirrors {
			if deleteErr := tx.Delete(ref); deleteErr != nil {
				return deleteErr
			}
		}
		return nil
	})
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return messagingmaint.KeptOwnerDeleting, nil
	case errors.Is(err, docstore.ErrPath):
		return messagingmaint.KeptMalformed, nil
	case err != nil:
		return "", classify(err)
	}
	return result, nil
}

// classify says what the queue should do about a failed call.
func classify(err error) error {
	var fault *docstore.CallError
	switch {
	case errors.Is(err, queue.ErrLease), errors.Is(err, context.Canceled):
		// The claim is gone: FromError aborts on these as they are.
		return err
	case errors.As(err, &fault) && fault.Kind == docstore.KindTransient:
		return queue.Classify(err, queue.Retry(CauseUnavailable, 0))
	case errors.Is(err, context.DeadlineExceeded):
		return queue.Classify(err, queue.Retry(CauseUnavailable, 0))
	default:
		return queue.Classify(err, queue.Fail(CauseRejected))
	}
}

// refOf turns a stored relative path into a document reference, and reports false for a
// path that names no document: an odd number of segments, or an empty or dotted one.
func refOf(path string) (docstore.Ref, bool) {
	parts := strings.Split(path, "/")
	if len(parts) < 2 {
		return docstore.Ref{}, false
	}
	return docOf(parts[0], parts[1], parts[2:]...)
}

// docOf builds a reference from segments, and reports false when a segment cannot be one
// (empty, dotted or holding a slash), so an id never addresses another document.
func docOf(collection, id string, more ...string) (docstore.Ref, bool) {
	ref, err := docstore.Doc(collection, id, more...)
	return ref, err == nil
}

func lastSegment(path string) string {
	return path[strings.LastIndex(path, "/")+1:]
}

// timeOf returns a stored timestamp, or zero for a missing field or another type.
func timeOf(value any) time.Time {
	if at, ok := value.(time.Time); ok {
		return at
	}
	return time.Time{}
}

// textOf returns a stored string, or "" for a missing field or another type.
func textOf(value any) string {
	if text, ok := value.(string); ok {
		return text
	}
	return ""
}

// truthy mirrors Python's truthiness for the stored flag and owner fields. A value of a
// type this does not know counts as set, so an unexpected shape keeps the row.
func truthy(value any) bool {
	switch typed := value.(type) {
	case nil:
		return false
	case bool:
		return typed
	case string:
		return typed != ""
	case int64:
		return typed != 0
	case float64:
		return typed != 0
	}
	return true
}

// Package pythonbatch reads Python's batch state for the isolated Go shadow.
package pythonbatch

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Reads is the subset of docstore.Reader used by the shadow.
type Reads interface {
	Lookup(context.Context, []docstore.Ref) ([]docstore.Snapshot, error)
	ScanChildren(context.Context, docstore.Ref, docstore.GroupScan) ([]docstore.ScanRow, error)
	ReadDeletionMarker(context.Context, string) (map[string]any, error)
}

// Source reads the same database as Python's batch store (backend/database/batch_pipeline_store.py:375-378
// and backend/database/_client.py:324-347,398-405). The binary supplies the validated stage namespace.
type Source struct {
	R         Reads
	Namespace string
	Clock     clock.Clock
	// CountCall observes every read attempt, including empty results and errors.
	// The callback can run concurrently and must not block.
	CountCall func(kind string)
}

var _ shadow.PythonState = Source{}

var errUnreadable = errors.New("pythonbatch: unreadable batch state")

// Jobs returns job observations in requested segment order.
func (s Source) Jobs(ctx context.Context, a queue.Admitting, segments []string) ([]shadow.PythonJob, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	snaps, err := s.lookupSegments(ctx, a.Tenant(), "jobs", segments)
	if err != nil {
		return nil, err
	}
	jobs := make([]shadow.PythonJob, len(snaps))
	for i, snap := range snaps {
		job, err := jobView(snap.segment, snap.Snapshot)
		if err != nil {
			return nil, err
		}
		jobs[i] = job
	}
	return jobs, nil
}

// Results returns result-log observations in requested segment order.
func (s Source) Results(ctx context.Context, a queue.Admitting, segments []string) ([]shadow.PythonResult, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	snaps, err := s.lookupSegments(ctx, a.Tenant(), "results", segments)
	if err != nil {
		return nil, err
	}
	results := make([]shadow.PythonResult, len(snaps))
	for i, snap := range snaps {
		result, err := resultView(snap.segment, snap.Snapshot)
		if err != nil {
			return nil, err
		}
		results[i] = result
	}
	return results, nil
}

type segmentSnapshot struct {
	segment string
	docstore.Snapshot
}

func (s Source) lookupSegments(ctx context.Context, owner, table string, segments []string) ([]segmentSnapshot, error) {
	if len(segments) == 0 {
		return nil, nil
	}
	if len(segments) > 100 {
		return nil, docstore.ErrPath
	}
	refs := make([]docstore.Ref, len(segments))
	for i, segment := range segments {
		ref, err := s.ref(table, segment)
		if err != nil {
			return nil, err
		}
		refs[i] = ref
	}
	snaps, err := s.lookup(ctx, refs)
	if err != nil {
		return nil, err
	}
	if len(snaps) != len(segments) {
		return nil, errUnreadable
	}
	rows := make([]segmentSnapshot, len(segments))
	for i, segment := range segments {
		snap := snaps[i]
		if err := verifySegment(snap, owner, segment); err != nil {
			return nil, err
		}
		rows[i] = segmentSnapshot{segment: segment, Snapshot: snap}
	}
	return rows, nil
}

func verifySegment(snap docstore.Snapshot, owner, segment string) error {
	if !snap.Exists {
		return nil
	}
	if field[string](snap.Fields, "owner_id") != owner {
		return docstore.ErrOwnerMismatch
	}
	if field[string](snap.Fields, "segment_id") != segment {
		return errUnreadable
	}
	return nil
}

// OwnerTail reads the stored tail and sequence of the owner's commit log.
func (s Source) OwnerTail(ctx context.Context, a queue.Admitting, owner string) (string, int64, error) {
	if err := checkOwner(a.Err(), a.Tenant(), owner); err != nil {
		return "", 0, err
	}
	// backend/utils/batch_pipeline/scheduler.py:76-77 keys owners by hex SHA-256 of the uid.
	key := sha256.Sum256([]byte(owner))
	ref, err := s.ref("owners", hex.EncodeToString(key[:]))
	if err != nil {
		return "", 0, err
	}
	snaps, err := s.lookup(ctx, []docstore.Ref{ref})
	if err != nil {
		return "", 0, err
	}
	if len(snaps) != 1 {
		return "", 0, errUnreadable
	}
	// A new owner row may have no log yet. Only return the stored pair, without
	// synthesizing a tail from the watermark (backend/utils/batch_pipeline/merge.py:946,989-995).
	fields := snaps[0].Fields
	tail, sequence := field[string](fields, "log_tail"), field[int64](fields, "log_sequence")
	if !optionalField[string](fields, "log_tail") || !optionalField[int64](fields, "log_sequence") ||
		sequence < 0 || (sequence > 0) != (tail != "") {
		return "", 0, errUnreadable
	}
	return tail, sequence, nil
}

func (s Source) ref(table, id string) (docstore.Ref, error) {
	// backend/database/batch_pipeline_store.py:162-174 maps batch tables to namespace_table.
	if s.Namespace == "" {
		return docstore.Ref{}, docstore.ErrPath
	}
	return docstore.Doc(s.Namespace+"_"+table, id)
}

func (s Source) lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error) {
	s.count("batchshadowd:lookup")
	return s.R.Lookup(ctx, refs)
}

func checkOwner(liveErr error, tenant, owner string) error {
	if liveErr != nil {
		return liveErr
	}
	if tenant != owner {
		return docstore.ErrOwnerMismatch
	}
	return nil
}

func (s Source) count(label string) {
	if s.CountCall != nil {
		s.CountCall(label)
	}
}

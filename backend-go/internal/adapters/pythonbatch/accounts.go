package pythonbatch

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Accounts checks the Python deletion marker for shadow work. The zero funding snapshot
// lets the isolated shadow run without asserting a billing revision or BYOK status.
type Accounts struct{ Source *Source }

var _ batchunit.Accounts = Accounts{}

// Deleting reports whether Python holds a deletion marker for the scoped owner.
func (s Source) Deleting(ctx context.Context, a queue.Admitting, owner string) (bool, error) {
	if err := checkOwner(a.Err(), a.Tenant(), owner); err != nil {
		return false, err
	}
	return s.deleting(ctx, owner)
}

// Admissible checks the deletion fence before shadow admission.
func (a Accounts) Admissible(ctx context.Context, scope queue.Admitting, owner string) (batchunit.AccountFunding, error) {
	if err := checkOwner(scope.Err(), scope.Tenant(), owner); err != nil {
		return batchunit.AccountFunding{}, err
	}
	return batchunit.AccountFunding{}, a.Source.accountFence(ctx, owner)
}

// Runnable checks the deletion fence before shadow work.
func (a Accounts) Runnable(ctx context.Context, g queue.Guarded, owner string) (batchunit.AccountFunding, error) {
	if err := checkOwner(g.Err(), g.Tenant(), owner); err != nil {
		return batchunit.AccountFunding{}, err
	}
	return batchunit.AccountFunding{}, a.Source.accountFence(ctx, owner)
}

func (s Source) deleting(ctx context.Context, owner string) (bool, error) {
	// backend/database/batch_pipeline_privacy.py:827-832 reads account_deletions/{uid}.
	// The shadow conservatively holds on any marker, per the shadow design.
	s.count("batchshadowd:read_deletion_marker")
	marker, err := s.R.ReadDeletionMarker(ctx, owner)
	return marker != nil, err
}

func (s Source) accountFence(ctx context.Context, owner string) error {
	deleting, err := s.deleting(ctx, owner)
	if err != nil {
		return classifyRead(err)
	}
	if deleting {
		return queue.Classify(docstore.ErrOwnerDeleting, queue.Hold(CausePythonHeld, time.Minute))
	}
	return nil
}

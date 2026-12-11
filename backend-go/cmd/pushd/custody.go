package main

import (
	"context"
	"errors"
	"fmt"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// ownerSource reads the owner's private-cloud switches behind the account deletion fence.
type ownerSource interface {
	Owner(ctx context.Context, uid string) (pushdowner.Owner, error)
}

// custodian commits one private-cloud window and returns its opcode-203 receipt.
type custodian interface {
	Commit(ctx context.Context, uid string, encrypted bool, w pushd.Window) (pushd.Receipt, error)
}

// openCustody opens PUSHD_CUSTODY=live: the Firestore owner fence and the GCS custody
// writer. Opening makes no RPC. It returns the custodian, the owner source the settings read
// goes through, and a release function.
func openCustody(ctx context.Context, a adapterConfig, m *metrics) (custodian, ownerSource, func() error, error) {
	docs, err := docstore.Open(ctx, a.firestore, custodyAccounting(m))
	if err != nil {
		return nil, nil, nil, fmt.Errorf("pushd custody firestore: %w", err)
	}
	storage, err := gcs.NewService(ctx, option.WithScopes(gcs.DevstorageReadWriteScope))
	if err != nil {
		return nil, nil, nil, errors.Join(fmt.Errorf("pushd custody storage: %w", err), docs.Close())
	}
	owner := pushdowner.Store{Docs: docs, Clock: clock.System{}}
	return newCustodian(storage.Objects, a, owner), owner, docs.Close, nil
}

// custodyAccounting counts the owner fence's Firestore reads in
// omi_pushd_firestore_reads_total{op="custody_<kind>"}: the reads-per-committed-window figure
// custody rev 2 requires before the canary is sized. The emulator measures 12 per committed
// two-object window: three reads (deletion marker, legal-hold gate, conversation tombstone)
// for each of the four per-object ownership checks, before and after each write. All four
// checks stay; the pass line is 12 (SCA-8622, 2026-12-11).
func custodyAccounting(m *metrics) docstore.Accounting {
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, kind, _ string, count int) {
			m.firestoreReads.WithLabelValues("custody_" + kind).Add(float64(count))
		},
		Write: func(_, operation, _ string) { m.firestoreWrites.WithLabelValues("custody_" + operation).Inc() },
	}
}

// newCustodian is the GCS writer behind the owner fence; tests pass a probe for objects.
func newCustodian(objects *gcs.ObjectsService, a adapterConfig, fence pushdcustody.Fence) custodian {
	return pushdcustody.Writer{
		Objects: objects, Bucket: a.privateBucket, Codec: crypt.New(a.encryptionSecret), Fence: fence,
	}
}

// fencedSettings reads the owner behind the deletion fence before the other switches, so a
// deleting account is refused (conn.go closes it 1008) before anything is read, delivered
// or stored, and the custody switches come from the fenced read: private cloud sync and
// data_protection_level, which the inner source does not read.
type fencedSettings struct {
	owner ownerSource
	inner settingsSource
}

func (f fencedSettings) Settings(ctx context.Context, uid string) (pushd.Settings, error) {
	owner, err := f.owner.Owner(ctx, uid)
	if err != nil {
		return pushd.Settings{}, err
	}
	s, err := f.inner.Settings(ctx, uid)
	if err != nil {
		return pushd.Settings{}, err
	}
	s.PrivateCloudSync, s.Encrypted = owner.PrivateCloudSync, owner.Encrypted
	return s, nil
}

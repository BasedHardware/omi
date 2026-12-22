package main

import (
	"context"
	"errors"
	"fmt"
	"os"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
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
	Commit(ctx context.Context, uid string, encrypted bool, w pushd.SealedWindow) (pushd.Receipt, error)
}

// openCustody opens PUSHD_CUSTODY=live: the Firestore owner fence, the GCS custody writer,
// the C1 window buffer, the C2 producer token store and the L3 projection debt marker on the
// same Firestore database. Opening
// makes no RPC; it reads /proc once for the producer identity. It returns the custody ports,
// the owner source the settings read goes through, and a release function.
func openCustody(ctx context.Context, a adapterConfig, m *metrics) (custodyPorts, ownerSource, func() error, error) {
	docs, err := docstore.Open(ctx, a.firestore, custodyAccounting(m))
	if err != nil {
		return custodyPorts{}, nil, nil, fmt.Errorf("pushd custody firestore: %w", err)
	}
	storage, err := gcs.NewService(ctx, option.WithScopes(gcs.DevstorageReadWriteScope))
	if err != nil {
		return custodyPorts{}, nil, nil, errors.Join(fmt.Errorf("pushd custody storage: %w", err), docs.Close())
	}
	// The token store has its own client so its reads are metered apart from the fence's
	// per-window reads (op custody_token_<kind>).
	tokenDocs, err := docstore.Open(ctx, a.firestore, custodyTokenAccounting(m))
	if err != nil {
		return custodyPorts{}, nil, nil, errors.Join(fmt.Errorf("pushd custody token firestore: %w", err), docs.Close())
	}
	// The debt marker has its own client too: one deletion-marker read per Mark, which is per
	// committed window (op custody_debt_<kind>). Python's mark_many reads nothing.
	debtDocs, err := docstore.Open(ctx, a.firestore, prefixedAccounting(m, "custody_debt_"))
	if err != nil {
		return custodyPorts{}, nil, nil, errors.Join(fmt.Errorf("pushd custody debt firestore: %w", err),
			tokenDocs.Close(), docs.Close())
	}
	release := func() error { return errors.Join(debtDocs.Close(), tokenDocs.Close(), docs.Close()) }
	tokens, err := openRecordStore(tokenDocs, a.record, os.ReadFile, m)
	if err != nil {
		return custodyPorts{}, nil, nil, errors.Join(err, release())
	}
	owner := pushdowner.Store{Docs: docs, Clock: clock.System{}}
	ports := custodyPorts{
		writer: newCustodian(storage.Objects, a, owner), windows: newC1Windows, tokens: tokens,
		debt: pushdprojection.Debt{Docs: debtDocs, Clock: clock.System{}},
	}
	return ports, owner, release, nil
}

// custodyAccounting counts the owner fence's Firestore reads in
// omi_pushd_firestore_reads_total{op="custody_<kind>"}: the reads-per-committed-window figure
// the custody owner pinned at 12 (four fence checks of three reads each).
func custodyAccounting(m *metrics) docstore.Accounting { return prefixedAccounting(m, "custody_") }

// custodyTokenAccounting counts the C2 producer-token transactions' reads and writes under
// op custody_token_<kind>: per conversation, not per window.
func custodyTokenAccounting(m *metrics) docstore.Accounting {
	return prefixedAccounting(m, "custody_token_")
}

func prefixedAccounting(m *metrics, prefix string) docstore.Accounting {
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, kind, _ string, count int) {
			m.firestoreReads.WithLabelValues(prefix + kind).Add(float64(count))
		},
		Write: func(_, operation, _ string) { m.firestoreWrites.WithLabelValues(prefix + operation).Inc() },
	}
}

// Only definitive refusals authorize generation-specific cleanup. Keep the
// original error so an account-wide fence still stops the whole socket.
func eraseRefusedManifest(err error) bool {
	return errors.Is(err, pushdowner.ErrConversationDeleted) || errors.Is(err, pushdowner.ErrDestructiveOperation) || errors.Is(err, docstore.ErrOwnerDeleting)
}

// newCustodian is the GCS writer behind the owner fence; tests pass a probe for objects.
func newCustodian(objects *gcs.ObjectsService, a adapterConfig, fence pushdcustody.Fence) custodian {
	return pushdcustody.Writer{
		RegionalBucket: a.regionalBucket, RegionalPercent: a.regionalPercent,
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

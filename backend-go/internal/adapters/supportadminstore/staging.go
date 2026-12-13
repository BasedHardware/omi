package supportadminstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// StagingPorts supplies the local inspection adapters and explicit refusals for
// owner ports awaiting their custody contracts. A nil store is inventory only.
func StagingPorts(docs *docstore.Store, redis *redisx.Client, clk clock.Clock) (supportadmin.Ports, error) {
	return stagingPorts(docs, redis, clk, actionID)
}

func stagingPorts(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, nextID func(time.Time) (string, error)) (supportadmin.Ports, error) {
	missing := pendingSupportPorts{}
	var store *Store
	var audit *AuditStore
	var meter supportadmin.FairMeter = missing
	if docs != nil {
		var err error
		store, err = New(docs, nil)
		if err != nil {
			return supportadmin.Ports{}, err
		}
		audit, err = NewAudit(stagingAuditDocs{docs}, clk)
		if err != nil {
			return supportadmin.Ports{}, err
		}
		audit.nextID = nextID
	}
	if redis != nil {
		configured, err := NewMeter(redis, clk, false, 60)
		if err != nil {
			return supportadmin.Ports{}, err
		}
		meter = configured
	}
	return supportadmin.Ports{
		Identity: missing, Targets: store, Audit: audit, FairUse: store, Feedback: store, Chunks: store, Meter: meter,
		Directory: missing, Accounts: missing, Conversations: missing, Expiry: missing,
		Chat: missing, Diagnostics: missing, Ledger: missing, Clock: clk,
	}, nil
}

type pendingSupportPorts struct{}

var errPendingPort = errors.New("support-admin owner port unavailable")

func (pendingSupportPorts) Operator(context.Context, apix.Call, bool) (supportadmin.Operator, bool) {
	return supportadmin.Operator{}, false
}

func (pendingSupportPorts) ResolveEmail(context.Context, apix.Call, string) (string, error) {
	return "", errPendingPort
}

func (pendingSupportPorts) ReadAccount(context.Context, apix.Call, supportadmin.TargetUID, time.Time) (supportadmin.AccountUsage, error) {
	return supportadmin.AccountUsage{}, errPendingPort
}

func (pendingSupportPorts) ReadWindow(context.Context, apix.Call, supportadmin.TargetUID, supportadmin.Window, int) ([]supportadmin.ConversationMetadata, error) {
	return nil, errPendingPort
}

func (pendingSupportPorts) Normalize(context.Context, apix.Call, supportadmin.TargetUID, supportadmin.FairState, map[string]any) (supportadmin.FairState, bool, error) {
	return supportadmin.FairState{}, false, errPendingPort
}

func (pendingSupportPorts) Speech(context.Context, apix.Call, supportadmin.TargetUID) supportadmin.Speech {
	return supportadmin.Speech{}
}

func (pendingSupportPorts) DGBudget(context.Context, apix.Call, supportadmin.TargetUID) (int64, bool) {
	return 0, false
}

func (pendingSupportPorts) Invalidate(context.Context, apix.Call, supportadmin.TargetUID) error {
	return errPendingPort
}

func (pendingSupportPorts) FeedbackContext(context.Context, apix.Call, supportadmin.TargetUID, supportadmin.ContextQuery) (supportadmin.FeedbackContext, error) {
	return supportadmin.FeedbackContext{}, errPendingPort
}

func (pendingSupportPorts) TicketOwner(context.Context, apix.Call, string) (string, error) {
	return "", errPendingPort
}

func (pendingSupportPorts) Bundle(context.Context, apix.Call, supportadmin.TargetUID, string) (map[string]any, error) {
	return nil, errPendingPort
}

func (pendingSupportPorts) Evidence(context.Context, apix.Call, supportadmin.TargetUID, []string) (map[string]supportadmin.SyncEvidence, error) {
	return nil, errPendingPort
}

type stagingAuditDocs struct{ docs *docstore.Store }

func (a stagingAuditDocs) Create(ctx context.Context, collection, id string, fields map[string]any) error {
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		return err
	}
	return a.docs.Global(ctx, func(tx *docstore.GlobalTx) error { return tx.Create(ref, fields) })
}

func (a stagingAuditDocs) UpdateExisting(ctx context.Context, collection, id string, fields map[string]any) error {
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		return err
	}
	return a.docs.Global(ctx, func(tx *docstore.GlobalTx) error { return tx.Update(ref, fields) })
}

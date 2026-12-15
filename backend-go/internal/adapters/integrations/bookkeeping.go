package integrations

import (
	"context"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/integrationfanout"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type healthAttempt struct {
	ConversationID string                        `firestore:"conversation_id"`
	Revision       int64                         `firestore:"revision"`
	AppID          string                        `firestore:"app_id"`
	ClaimToken     int64                         `firestore:"claim_token"`
	Number         int                           `firestore:"number"`
	Status         int                           `firestore:"status"`
	Failure        integrationfanout.Failure     `firestore:"failure"`
	Disposition    integrationfanout.Disposition `firestore:"disposition"`
}

type terminalEffects struct {
	ConversationID string                        `firestore:"conversation_id"`
	Revision       int64                         `firestore:"revision"`
	AppID          string                        `firestore:"app_id"`
	ClaimToken     int64                         `firestore:"claim_token"`
	Number         int                           `firestore:"number"`
	Status         int                           `firestore:"status"`
	Failure        integrationfanout.Failure     `firestore:"failure"`
	Disposition    integrationfanout.Disposition `firestore:"disposition"`
	RecordUsage    bool                          `firestore:"record_usage"`
	Message        string                        `firestore:"message"`
	DeadLetter     bool                          `firestore:"dead_letter"`
	IdempotencyKey string                        `firestore:"idempotency_key"`
}

// Bookkeep commits typed effect descriptors and acknowledges the pending receipt
// in one transaction. Never copy request bodies, headers or URLs into these rows.
func (s Receipts) Bookkeep(ctx context.Context, g queue.Guarded, a integrationfanout.Attempt) error {
	ref, err := receiptRef(g.Tenant(), a.Receipt)
	if err != nil {
		return storeError(err)
	}
	key := receiptKey(a.Receipt)
	attemptRef, err := docstore.Doc("users", g.Tenant(), "integration_attempts", key+"-"+strconv.FormatInt(a.ClaimToken, 10))
	if err != nil {
		return storeError(err)
	}
	effectsRef, err := docstore.Doc("users", g.Tenant(), "integration_terminal_effects", key)
	if err != nil {
		return storeError(err)
	}
	return storeError(s.Store.Fenced(ctx, g, g.Tenant(), func(tx *docstore.Tx) error {
		return bookkeep(tx, ref, attemptRef, effectsRef, a)
	}))
}

func bookkeep(tx *docstore.Tx, ref, attemptRef, effectsRef docstore.Ref, a integrationfanout.Attempt) error {
	var prior healthAttempt
	found, getErr := tx.Get(attemptRef, &prior)
	if getErr != nil {
		return getErr
	}
	health := healthAttempt{
		ConversationID: a.ConversationID, Revision: a.Revision, AppID: a.AppID,
		ClaimToken: a.ClaimToken, Number: a.Number, Status: a.Status,
		Failure: a.Failure, Disposition: a.Disposition,
	}
	if a.Disposition != integrationfanout.Transient {
		var receipt storedReceipt
		// Only the winning settlement can publish terminal effects. A failed
		// Record, a legacy receipt or an already consumed receipt has no work.
		if _, readErr := tx.Get(ref, &receipt); readErr != nil {
			return readErr
		}
		if receipt.Pending == nil || *receipt.Pending != a {
			return nil
		}
		effects := terminalEffects{
			ConversationID: health.ConversationID, Revision: health.Revision, AppID: health.AppID,
			ClaimToken: health.ClaimToken, Number: health.Number, Status: health.Status,
			Failure: health.Failure, Disposition: health.Disposition, RecordUsage: a.RecordUsage, Message: a.Message,
			DeadLetter: a.DeadLetter, IdempotencyKey: a.IdempotencyKey,
		}
		if createErr := tx.Create(effectsRef, effects); createErr != nil {
			return createErr
		}
		receipt.Pending = nil
		if setErr := tx.Set(ref, receipt); setErr != nil {
			return setErr
		}
	}
	if found {
		return nil
	}
	return tx.Create(attemptRef, health)
}

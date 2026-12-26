package adminopstailstore

import (
	"context"
	"crypto/rand"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Audit writes operator records to the pinned customer data plane.
type Audit struct {
	DB    *docstore.Store
	Clock clock.Clock
}

// Start persists a unique intent without storing request bodies or account identifiers.
func (a Audit) Start(ctx context.Context, c apix.Call, op adminopstail.Action) (string, error) {
	if c.Principal().Class != apix.AuthSupportCaller || op.Principal == "" || op.Principal != c.Principal().RateKey {
		return "", docstore.ErrOwnerMismatch
	}
	var suffix [6]byte
	if _, err := rand.Read(suffix[:]); err != nil {
		return "", err
	}
	now := a.Clock.Now().UTC()
	id := now.Format("20060102T150405Z-") + hex.EncodeToString(suffix[:])
	ref, err := docstore.Doc("support_actions", id)
	if err != nil {
		return "", err
	}
	attrs := map[string]any{"caller": op.Principal, "service": "omi-support-api"}
	switch op.Command {
	case "transcription-credit revoke", "transcription-credit grant", "hold place", "hold release", "held-uploads cancel", "dsar export":
		attrs["approval_id"] = nil
		if op.Approval != "" {
			attrs["approval_id"] = op.Approval
		}
	case "conversation show":
		attrs["customer_consent"], attrs["conversation_id"] = op.Consent, op.Conversation
	}
	if op.Note != "" {
		attrs["approval_note_id"] = op.Note
	}
	fields := map[string]any{"schema_version": "support_action.v1", "ticket": op.Ticket, "actor": op.Actor, "agent": op.Agent, "principal": op.Principal,
		"reason": op.Reason, "command": op.Command, "apply": op.Apply, "started_at": now, "outcome": "started", "args_digest": op.Digest,
		"attributes": attrs}
	if err := c.Err(); err != nil {
		return "", err
	}
	return id, a.DB.Global(ctx, func(tx *docstore.GlobalTx) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		return tx.Create(ref, fields)
	})
}

// Finish changes only a started intent for the same authenticated caller.
func (a Audit) Finish(ctx context.Context, c apix.Call, id string, record adminopstail.Outcome) error {
	ref, err := docstore.Doc("support_actions", id)
	if err != nil {
		return err
	}
	changes := map[string]any{"summary": record.Summary, "before_digest": record.Before, "finished_at": a.Clock.Now().UTC()}
	if record.ErrorType == "" {
		changes["outcome"] = "succeeded"
		changes["after_digest"] = record.After
	} else {
		changes["outcome"] = "failed"
		changes["error_type"] = record.ErrorType
	}
	principal := c.Principal()
	if err := c.Err(); err != nil {
		return err
	}
	return a.DB.Global(ctx, func(tx *docstore.GlobalTx) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		var fields map[string]any
		ok, err := tx.Get(ref, &fields)
		if err != nil {
			return err
		}
		if !ok || principal.Class != apix.AuthSupportCaller || fields["principal"] != principal.RateKey || fields["outcome"] != "started" {
			return docstore.ErrOwnerMismatch
		}
		return tx.Update(ref, changes)
	})
}

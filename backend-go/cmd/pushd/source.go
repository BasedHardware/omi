package main

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devwebhook"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type sourceOwner struct {
	stopped func() error
	uid     string
}

func (o sourceOwner) Err() error     { return o.stopped() }
func (o sourceOwner) Tenant() string { return o.uid }

// ReadTenant checks the account marker in the same snapshot as the source.
func liveSource(docs *docstore.Store, clk clock.Clock) devwebhook.SourceCheck {
	return func(ctx context.Context, uid string, hook devwebhook.Webhook, id string) bool {
		if !docstore.StorableID(uid) {
			return false
		}
		allowed := false
		err := docs.ReadTenant(ctx, sourceOwner{ctx.Err, uid}, func(tx docstore.TenantReadTx) error {
			allowed = false
			var owner struct {
				Deleted bool `firestore:"deleted"`
			}
			exists, err := tx.Get(nil, &owner)
			if err != nil || !exists || owner.Deleted {
				return err
			}
			if hook == devwebhook.AudioBytes {
				allowed = true
				return nil
			}
			if hook != devwebhook.RealtimeTranscript || !docstore.StorableID(id) {
				return nil
			}
			allowed, err = recordingVisible(tx, id, clk.Now())
			return err
		})
		return err == nil && allowed
	}
}

var sourceFields = []string{
	"id", "status", "created_at", "started_at", "finished_at", "deleted", "discarded", "is_locked",
	"recording", "home_hidden", "home_hidden_reason", "pre_pairing_quarantined", "pre_pairing_quarantine_hold",
	"dream_duplicate_of", "sync_merged_into", "sync_bridge_pending", "sync_processing_hold.held",
	"record_projection_revision", "record_upload_failed", "record_audio_partial", "record_lane_owner",
	"summary_blocked_reason", "relevance_decision", "sync_relevance_user_kept", "has_photos", "starred",
	"folder_user_set", "structured.title_provenance", "external_data.from_segments_client_session_id",
	"v3_audio_erased", "v3_audio_purge_pending", "deleted_spans",
}

func recordingVisible(tx docstore.TenantReadTx, id string, now time.Time) (bool, error) {
	cards, err := tx.GetMasked("conversations", []string{id}, sourceFields)
	if err != nil || len(cards) != 1 || !cards[0].Exists {
		return false, err
	}
	row := cards[0].Fields
	if status, ok := row["status"].(string); !ok || status == "" {
		return false, nil
	}
	visible, err := rowvisible.Visible(row, readmodel.Visibility{IncludeRecordings: true, HideHome: true, Now: now})
	if err != nil || !visible {
		return false, err
	}
	for _, key := range []string{"is_locked", "sync_merged_into", "pre_pairing_quarantine_hold", "v3_audio_erased", "v3_audio_purge_pending", "deleted_spans"} {
		if session.Truthy(row[key]) {
			return false, nil
		}
	}
	hold, ok := row["sync_processing_hold"].(map[string]any)
	if (!ok && row["sync_processing_hold"] != nil) || session.Truthy(hold["held"]) {
		return false, nil
	}
	return sourceMarkersClear(tx, id, row)
}

func sourceMarkersClear(tx docstore.TenantReadTx, id string, row map[string]any) (bool, error) {
	ids := []string{id}
	if stored, ok := row["id"].(string); ok && docstore.StorableID(stored) {
		ids = append(ids, stored)
	}
	external, ok := row["external_data"].(map[string]any)
	if !ok && row["external_data"] != nil {
		return false, nil
	}
	if v := external["from_segments_client_session_id"]; v != nil {
		sid, ok := v.(string)
		if !ok || !docstore.StorableID(sid) {
			return false, nil
		}
		ids = append(ids, sid)
	}
	markers, err := tx.DeletedConversations(ids)
	if err != nil {
		return false, err
	}
	for _, key := range ids {
		if deleted, checked := markers[key]; !checked || deleted {
			return false, nil
		}
	}
	return true, nil
}

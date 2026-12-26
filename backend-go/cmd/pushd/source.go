package main

import (
	"context"
	"errors"
	"strings"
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
func liveSource(docs *docstore.Store, clk clock.Clock, m *metrics) devwebhook.SourceCheck {
	return func(ctx context.Context, uid string, hook devwebhook.Webhook, id string) bool {
		if !docstore.StorableID(uid) {
			return false
		}
		scope := "realtime"
		if hook == devwebhook.AudioBytes {
			scope = "account"
		}
		return checkSource(ctx, clk, m, scope, func() (string, error) {
			result := "hidden"
			err := docs.ReadTenant(ctx, sourceOwner{ctx.Err, uid}, func(tx docstore.TenantReadTx) error {
				result = "hidden"
				var owner struct {
					Deleted bool `firestore:"deleted"`
				}
				exists, err := tx.Get(nil, &owner)
				switch {
				case err != nil:
					return err
				case !exists:
					result = "no_row"
				case owner.Deleted:
					result = "deleted"
				case hook == devwebhook.AudioBytes:
					result = "allowed"
				case hook == devwebhook.RealtimeTranscript && docstore.StorableID(id):
					result, err = recordingState(tx, id, clk.Now())
				case id == "":
					result = "no_row"
				}
				return err
			})
			return result, err
		})
	}
}

func checkSource(ctx context.Context, clk clock.Clock, m *metrics, scope string, read func() (string, error)) bool {
	start := clk.Now()
	defer func() { m.sourceSeconds.WithLabelValues(scope).Observe(clk.Now().Sub(start).Seconds()) }()
	for attempt := 0; ; attempt++ {
		if ctx.Err() != nil {
			return false
		}
		result, err := read()
		switch {
		case errors.Is(err, docstore.ErrOwnerDeleting):
			result = "deleted"
		case err != nil:
			result = "read_failed"
		}
		m.sourceChecks.WithLabelValues(scope, result).Inc()
		pending := scope == "realtime" && (result == "no_row" || result == "no_status")
		if attempt != 0 || (!pending && result != "read_failed") {
			return result == "allowed" && ctx.Err() == nil
		}
		select {
		case <-ctx.Done():
			return false
		case <-clk.After(50 * time.Millisecond):
		}
	}
}

var sourceFields = []string{
	"id", "status", "created_at", "started_at", "finished_at", "deleted", "discarded", "is_locked",
	"recording", "home_hidden", "home_hidden_reason", "pre_pairing_quarantined", "pre_pairing_quarantine_hold",
	"dream_duplicate_of", "sync_merged_into", "sync_bridge_pending", "sync_processing_hold.held",
	"record_projection_revision", "record_upload_failed", "record_audio_partial", "record_lane_owner",
	"summary_blocked_reason", "relevance_decision", "sync_relevance_user_kept", "has_photos", "starred",
	"folder_user_set", "structured.title_provenance", "external_data.from_segments_client_session_id",
	"v3_audio_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans", "claims",
}

func recordingState(tx docstore.TenantReadTx, id string, now time.Time) (string, error) {
	cards, err := tx.GetMasked("conversations", []string{id}, sourceFields)
	if err != nil {
		return "", err
	}
	if len(cards) != 1 {
		return "", errors.New("unexpected source count")
	}
	row := cards[0].Fields
	if session.Truthy(row["deleted"]) {
		return "deleted", nil
	}
	state, err := sourceMarkers(tx, id, row)
	if err != nil || state != "allowed" {
		return state, err
	}
	if !cards[0].Exists {
		return "no_row", nil
	}
	if status, ok := row["status"].(string); !ok || strings.TrimSpace(status) == "" {
		return "no_status", nil
	}
	visible, err := rowvisible.Visible(row, readmodel.Visibility{IncludeRecordings: true, HideHome: true, Now: now})
	if err != nil || !visible {
		return "hidden", err
	}
	for _, key := range []string{"is_locked", "sync_merged_into", "pre_pairing_quarantine_hold", "v3_audio_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans"} {
		if session.Truthy(row[key]) {
			return "hidden", nil
		}
	}
	hold, ok := row["sync_processing_hold"].(map[string]any)
	if (!ok && row["sync_processing_hold"] != nil) || session.Truthy(hold["held"]) {
		return "hidden", nil
	}
	return "allowed", nil
}

func sourceMarkers(tx docstore.TenantReadTx, id string, row map[string]any) (string, error) {
	ids := []string{id}
	if stored, ok := row["id"].(string); ok && docstore.StorableID(stored) {
		ids = append(ids, stored)
	}
	external, ok := row["external_data"].(map[string]any)
	if !ok && row["external_data"] != nil {
		return "hidden", nil
	}
	if v := external["from_segments_client_session_id"]; v != nil {
		sid, ok := v.(string)
		if !ok || !docstore.StorableID(sid) {
			return "hidden", nil
		}
		ids = append(ids, sid)
	}
	if raw := row["claims"]; raw != nil {
		claims, ok := raw.([]any)
		if !ok {
			return "hidden", nil
		}
		for _, v := range claims {
			claim, _ := v.(map[string]any)
			id, _ := claim["conversation_id"].(string)
			if !docstore.StorableID(id) {
				return "hidden", nil
			}
			ids = append(ids, id)
		}
	}
	markers, err := tx.DeletedConversations(ids)
	if err != nil {
		return "hidden", err
	}
	for _, key := range ids {
		if deleted, checked := markers[key]; !checked {
			return "", errors.New("incomplete marker result")
		} else if deleted {
			return "deleted", nil
		}
	}
	return "allowed", nil
}

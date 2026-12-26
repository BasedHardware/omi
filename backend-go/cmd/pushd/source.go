package main

import (
	"context"
	"errors"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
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
func liveSource(docs *docstore.Store, clk clock.Clock, m *metrics, history historyLookup) devwebhook.SourceCheck {
	return func(ctx context.Context, uid string, hook devwebhook.Webhook, id string) bool {
		if !docstore.StorableID(uid) {
			return false
		}
		return checkSource(ctx, clk, m, "realtime", func() (string, error) {
			result := "hidden"
			var rule historygate.Settings
			if history != nil {
				rule = history(ctx, uid)
			}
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
				case (hook == devwebhook.AudioBytes || hook == devwebhook.RealtimeTranscript) && docstore.StorableID(id):
					snapshot := sourceSnapshot{
						tx: tx, uid: uid, now: clk.Now(), cards: disclosure.New(tx, uid),
						rule: rule, path: map[string]bool{}, verified: map[string]string{},
					}
					result, err = snapshot.recordingState(id)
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

func sourceFields() []string {
	return []string{
		"id", "status", "created_at", "started_at", "finished_at", "deleted", "discarded", "is_locked",
		"recording", "home_hidden", "home_hidden_reason", "pre_pairing_quarantined", "pre_pairing_quarantine_hold",
		"dream_duplicate_of", "sync_merged_into", "sync_bridge_pending", "sync_processing_hold.held",
		"record_projection_revision", "record_upload_failed", "record_audio_partial", "record_lane_owner",
		"summary_blocked_reason", "relevance_decision", "sync_relevance_user_kept", "has_photos", "starred",
		"folder_user_set", "structured.title_provenance", "external_data.from_segments_client_session_id",
		"v3_audio_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans", "claims",
		"owner_uid", "v3_derived", "v3_recording_ids", "v3_claims_transferred_to", "sync_merged_from",
		"external_data.merge_metadata.source_conversation_ids", "external_data.merge_metadata.earlier_source_ids",
		"data_protection_level", "capture_time_trust", "manual_end", "client_device_id", "device_key", "capture_device_key",
	}
}

type sourceSnapshot struct {
	tx       docstore.TenantReadTx
	uid      string
	now      time.Time
	cards    *disclosure.Cards
	rule     historygate.Settings
	path     map[string]bool
	verified map[string]string
}

func (s *sourceSnapshot) recordingState(id string) (string, error) {
	if !docstore.StorableID(id) || len(s.path) >= 16 || s.path[id] {
		return "hidden", nil
	}
	if destination, ok := s.verified[id]; ok {
		if destination != "" && !s.path[destination] {
			return "hidden", nil
		}
		return "allowed", nil
	}
	tx := s.tx
	cards, err := tx.GetMasked("conversations", []string{id}, sourceFields())
	if err != nil {
		return "", err
	}
	if len(cards) != 1 {
		return "", errors.New("unexpected source count")
	}
	row := cards[0].Fields
	if !s.owned(row) {
		return "hidden", nil
	}
	destination, valid := row["sync_merged_into"].(string)
	if !valid && row["sync_merged_into"] != nil {
		return "hidden", nil
	}
	if s.path[destination] {
		row = maps.Clone(row)
		row["deleted"], row["discarded"] = false, false
		delete(row, "sync_merged_into")
	}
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
	if state, err := s.visible(row); state != "allowed" || err != nil {
		return state, err
	}
	s.path[id] = true
	defer delete(s.path, id)
	if state, err := s.backing(row); err != nil || state != "allowed" {
		return state, err
	}
	s.verified[id] = destination
	return "allowed", nil
}

func (s *sourceSnapshot) owned(row map[string]any) bool {
	if owner := row["owner_uid"]; owner != nil && owner != s.uid {
		return false
	}
	switch row["data_protection_level"] {
	case "private", "e2ee":
		return false
	}
	return true
}

func (s *sourceSnapshot) visible(row map[string]any) (string, error) {
	if status, ok := row["status"].(string); !ok || strings.TrimSpace(status) == "" {
		return "no_status", nil
	}
	visible, err := rowvisible.Visible(row, readmodel.Visibility{IncludeRecordings: true, HideHome: true, Now: s.now})
	if err != nil || !visible {
		return "hidden", err
	}
	for _, key := range []string{"is_locked", "sync_bridge_pending", "v3_claims_transferred_to", "sync_merged_into", "pre_pairing_quarantine_hold", "v3_audio_erased", "v3_audio_purge_pending", "deleted_spans", "send_blocked_spans"} {
		if session.Truthy(row[key]) {
			return "hidden", nil
		}
	}
	hold, ok := row["sync_processing_hold"].(map[string]any)
	if (!ok && row["sync_processing_hold"] != nil) || session.Truthy(hold["held"]) {
		return "hidden", nil
	}
	if ok, err := s.cards.Allowed(row); !ok || err != nil {
		return "hidden", err
	}
	if hidden, err := s.historyHidden(row); hidden || err != nil {
		return "hidden", err
	}
	return "allowed", nil
}

func claimIDs(raw any) ([]string, bool) {
	if raw == nil {
		return nil, true
	}
	claims, ok := raw.([]any)
	if !ok {
		return nil, false
	}
	ids := make([]string, 0, len(claims))
	for _, v := range claims {
		claim, isMap := v.(map[string]any)
		id, isString := claim["conversation_id"].(string)
		if !isMap || !isString || !docstore.StorableID(id) {
			return nil, false
		}
		ids = append(ids, id)
	}
	return ids, true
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
	if claims, valid := claimIDs(row["claims"]); valid {
		ids = append(ids, claims...)
	} else {
		return "hidden", nil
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

func (s *sourceSnapshot) backing(row map[string]any) (string, error) {
	external, valid := row["external_data"].(map[string]any)
	if !valid && row["external_data"] != nil {
		return "hidden", nil
	}
	metadata, ok := external["merge_metadata"].(map[string]any)
	if !ok && external["merge_metadata"] != nil {
		return "hidden", nil
	}
	for _, group := range []struct {
		fields   map[string]any
		name     string
		required bool
	}{
		{row, "v3_recording_ids", session.Truthy(row["v3_derived"])}, {row, "sync_merged_from", false},
		{metadata, "source_conversation_ids", len(metadata) > 0}, {metadata, "earlier_source_ids", false},
	} {
		raw, present := group.fields[group.name]
		entries, list := raw.([]any)
		if (present && !list) || (group.required && len(entries) == 0) {
			return "hidden", nil
		}
		for _, entry := range entries {
			id, isString := entry.(string)
			if !isString {
				return "hidden", nil
			}
			if state, err := s.recordingState(id); state != "allowed" || err != nil {
				return state, err
			}
		}
	}
	return "allowed", nil
}

package syncstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// PlaybackRow applies the recording and claim checks in the same snapshot as the owner read.
func PlaybackRow(docs *docstore.Store, allows func(docstore.TenantReadTx, string, map[string]any) (bool, error), onDamage func()) func(context.Context, apix.Call, string, bool) (map[string]any, error) {
	return func(ctx context.Context, c apix.Call, id string, trim bool) (map[string]any, error) {
		if !validConversation(id) {
			return nil, nil
		}
		uid := c.Tenant()
		var row map[string]any
		err := docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			row = nil
			var data map[string]any
			ok, err := tx.Get([]string{"conversations", id}, &data)
			if err != nil || !ok || !playable(data, uid, id) {
				return err
			}
			allowed, err := allows(tx, uid, data)
			if err != nil || !allowed {
				return err
			}
			visible, err := visibleAudio(tx, data, id, trim)
			if err != nil || !visible {
				return err
			}
			audiospans.ForPlayback(data, onDamage)
			data["id"] = id
			row = data
			return nil
		})
		return row, err
	}
}

func playable(row map[string]any, uid, id string) bool {
	if v, ok := row["owner_uid"]; ok && v != uid {
		return false
	}
	if v, ok := row["id"]; ok && v != id {
		return false
	}
	return !truth(row["record_audio_removal_pending"]) && !truth(row["v3_pending"]) && !recordingDenied(row)
}

func visibleAudio(tx docstore.TenantReadTx, row map[string]any, id string, trim bool) (bool, error) {
	var marker map[string]any
	if found, err := tx.Get([]string{"deleted_conversations", id}, &marker); err != nil || found {
		return false, err
	}
	if !trim {
		cuts, valid := playback.RecordingCuts(row, "")
		if !valid || len(cuts) > 0 {
			return false, nil
		}
	}
	if !trim && !truth(row["recording"]) && !truth(row["claims"]) {
		return true, nil
	}
	return claimsVisible(tx, row, trim)
}

func claimsVisible(tx docstore.TenantReadTx, row map[string]any, trim bool) (bool, error) {
	var marker map[string]any
	claims, present := row["claims"]
	if !present && !trim {
		return true, nil
	}
	list, ok := claims.([]any)
	if !ok {
		return false, nil
	}
	for _, item := range list {
		claim, valid := item.(map[string]any)
		if !valid {
			return false, nil
		}
		cid, valid := claim["conversation_id"].(string)
		if !valid || !validConversation(cid) {
			return false, nil
		}
		if found, err := tx.Get([]string{"deleted_conversations", cid}, &marker); err != nil || found {
			return false, err
		}
	}
	return true, nil
}
